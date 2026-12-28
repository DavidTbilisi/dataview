"""The interactive screen: driven by keys, checked against the data and the terminal."""

import os
import random
import re
import select
import sqlite3
import sys
import time
from pathlib import Path

import pytest
from rich.cells import cell_len
from rich.color import ColorSystem

import dv.app
from dv.core.detect import make_datasource
from dv.core.errors import DvError
from dv.render.json_out import set_json
from dv.render.theme import console, set_charset
from dv.tui.app import CHART, CHARTS, QUERY, TABLE, Tui, clip, fit
from tests.test_cli import ANSI_RE, app, runner

EXPENSES = "examples/expenses.csv"


@pytest.fixture
def start(monkeypatch):
    """Open a file as the command would, without a terminal."""
    set_charset(True)
    set_json(False)             # a --json run in another test leaves the console silent

    def go(path, **options) -> Tui:
        source = make_datasource(Path(path), **options)
        monkeypatch.setattr(dv.app, "_source", source)
        return Tui(source, None)
    yield go
    set_charset(False)


def press(tui: Tui, *keys) -> str:
    """Send keys - a longer string is typed out - and return the screen without colour."""
    named = {"up", "down", "left", "right", "home", "end", "pageup", "pagedown", "esc", "back"}
    for key in keys:
        for k in ([key] if isinstance(key, tuple) or key in named else key):
            tui.attempt(lambda k=k: tui.handle(k))
    return ANSI_RE.sub("", "\n".join(tui.draw()))


def test_filter_applies_to_every_tab_and_clears(start):
    tui = start(EXPENSES)
    assert "44 ROWS" in press(tui)
    out = press(tui, "f", "category = 'study'", "\r")
    want = tui.ds.connection.execute("SELECT count(*) FROM data").fetchone()[0]
    assert tui.total == want < 44 and "FILTER: category = 'study'" in out
    assert "food" not in press(tui, "4") and "study" in press(tui)
    assert "44 ROWS" in press(tui, "x")


def test_a_filter_that_fails_changes_nothing(start):
    tui = start(EXPENSES)
    out = press(tui, "f", "nope = 3", "\r")
    assert "Could not apply" in out and "filter  nope = 3" in out       # still there to correct
    assert "44 ROWS" in press(tui, "esc") and tui.filter == ""
    assert "food" in press(tui, "2", "1")


def test_command_line_where_stays_when_the_filter_is_cleared(start):
    tui = start(EXPENSES, where="category = 'food' OR category = 'study'")
    before = tui.total
    press(tui, "f", "amount > 100 OR amount < 50", "\r")
    assert 0 < tui.total < before
    press(tui, "x")
    assert tui.total == before


def test_sort_goes_up_down_and_off(start):
    tui = start(EXPENSES)
    press(tui, "right", "right")
    file_order = [tui.at(i)["amount"] for i in range(tui.total)]
    for want in (sorted(file_order), sorted(file_order, reverse=True), file_order):
        press(tui, "s")
        assert [tui.at(i)["amount"] for i in range(tui.total)] == want


def test_find_steps_through_matches_both_ways(start):
    tui = start(EXPENSES)
    taxis = [i for i in range(tui.total) if tui.at(i)["note"] == "taxi"]
    press(tui, "/", "TAXI", "\r")
    seen = [tui.row]
    for _ in taxis:
        press(tui, "n")
        seen.append(tui.row)
    assert seen == [*taxis, taxis[0]] and tui.columns[tui.col].name == "note"
    press(tui, "N")
    assert tui.row == taxis[-1]
    assert "Nothing contains 'zzz'" in press(tui, "/", "zzz", "\r")


def test_keeping_a_value_matches_exactly_those_rows(start, tmp_path):
    src = tmp_path / "d.csv"
    src.write_text("name,at,n\no'brien,2026-01-01 10:00:00,1.50\nx,,\no'brien,2026-01-02,2\n")
    for col, want in ((0, 2), (1, 1), (2, 1)):
        tui = start(src)
        press(tui, *["right"] * col, "=")
        assert tui.total == want, tui.filter
    tui = start(src)
    press(tui, "down", "right", "=")
    assert tui.total == 1 and "IS NULL" in tui.filter


def test_every_chart_runs_on_a_file_that_suits_it(start):
    files = {"Graph": "examples/links.csv", "Scatter": "examples/study.csv"}
    for i, (name, command, _) in enumerate(CHARTS):
        tui = start(files.get(name, EXPENSES))
        tui.tab, tui.chart, tui.width, tui.height = CHART, i, 110, 40
        out = press(tui)
        assert f" {command[0]} " in out or name == "Graph 3D", name
        assert not re.search(r"Error|needs an? |Unknown", out), out


def test_a_chart_without_the_columns_it_needs_says_so(start):
    tui = start("examples/links.csv")
    tui.tab, tui.chart = CHART, next(i for i, c in enumerate(CHARTS) if c[0] == "Histogram")
    assert "needs a number column" in press(tui)


def test_chart_of_the_column_under_the_cursor(start):
    tui = start(EXPENSES)
    tui.width = 110
    assert "hist amount" in press(tui, "right", "right", "c")
    assert "group-by --sum amount category" in press(tui, "1", "left", "g", "]", "[")


def test_prompt_runs_sql_and_commands(start):
    tui = start(EXPENSES)
    out = press(tui, ":", "select sum(amount) from data", "\r")
    assert "6700.5" in out
    assert tui.tab == QUERY
    assert "Did you mean 'amount'" in press(tui, ":", "hist amoun", "\r")
    assert "already" in press(tui, ":", "tui", "\r", )
    press(tui, "esc", ":", "delete from data where amount > 100", "\r")
    assert tui.total == tui.ds.connection.execute("SELECT count(*) FROM data").fetchone()[0] < 44


def test_completion_and_history(start):
    tui = start(EXPENSES)
    press(tui, "f", "am\t > 100", "\r", "f")
    assert tui.filter == "amount > 100"
    press(tui, "\x15", "up")
    assert tui.prompt.text == "amount > 100"


def test_a_database_and_an_empty_table(start, tmp_path):
    file = tmp_path / "d.db"
    conn = sqlite3.connect(file)
    conn.executescript("CREATE TABLE t(a INTEGER, b TEXT); CREATE TABLE u(c TEXT)")
    conn.executemany("INSERT INTO t VALUES (?, ?)", [(i, f"v{i}") for i in range(500)])
    conn.commit()
    conn.close()
    tui = start(file, table="t")
    assert "v499" in press(tui, "end") and tui.row == 499
    tui = start(file, table="u")
    for key in ("down", "\r", "s", "=", "c", "1", "/", "x", "\r", "2", "3", "4"):
        assert "Error" not in press(tui, key)


def test_values_cannot_send_control_codes(start, tmp_path):
    src = tmp_path / "d.csv"
    src.write_text('a,b\n"x\x1b[2Jy","one\ntwo"\n')
    tui = start(src)
    for key in ("esc", "\r"):
        press(tui, key)
        assert "\x1b[2J" not in "".join(tui.draw())


def test_text_is_cut_and_filled_to_the_width(start):
    assert fit("日本語", 5) == "日本…" and cell_len(fit("日本語", 4)) == 4
    assert fit("7", 3, right=True) == "  7"
    assert ANSI_RE.sub("", clip("\x1b[1mabc\x1b[0mdef", 4)) == "abcd"
    assert ANSI_RE.sub("", clip("ab", 4)) == "ab  "


@pytest.mark.parametrize("path", [EXPENSES, "examples/links.csv", "odd"])
def test_random_use_never_breaks_the_screen(start, monkeypatch, tmp_path, path):
    """Whatever is pressed, the screen is exactly full and nothing goes wrong inside."""
    monkeypatch.setattr(console, "_color_system", ColorSystem.TRUECOLOR)
    if path == "odd":
        path = tmp_path / "odd.csv"
        path.write_text('名前,"a ""b""",-x,when\n日本語,1,,2026-01-01\n"two\nlines",,2.5,\n')
    rng = random.Random(8)
    tui = start(path)
    monkeypatch.setattr(tui, "explore", lambda argv: None)
    keys = ["up", "down", "left", "right", "home", "end", "pageup", "pagedown", "esc", "\t", "back",
            "\r", *"12345sfx/nN=cg:?r[]jk", "a", "o", " ", "1", "\x7f", "é"]
    for _ in range(500):
        if rng.random() < 0.05:
            tui.width, tui.height = rng.randint(20, 150), rng.randint(5, 50)
        event = ((rng.choice(["press", "in", "out", "drag", "release"]),
                  rng.randrange(tui.width), rng.randrange(tui.height))
                 if rng.random() < 0.2 else rng.choice(keys))
        if event == "q":
            continue
        tui.attempt(lambda event=event: tui.handle(event))
        rows = tui.draw()
        assert len(rows) == tui.height
        for row in rows:
            assert cell_len(ANSI_RE.sub("", row)) <= tui.width, (event, row)
        bad = tui.message and re.match(r"(\w*Error|KeyError|IndexError)\b", tui.message[0])
        assert not bad or "Parser" in bad[0] or "Binder" in bad[0], (event, tui.message)
    assert tui.tab in range(TABLE, QUERY + 1)


def test_needs_a_terminal():
    with pytest.raises(DvError, match="needs a terminal"):
        runner.invoke(app, [EXPENSES, "tui"], catch_exceptions=False)


@pytest.mark.filterwarnings("ignore:.*forkpty:DeprecationWarning")
def test_on_a_real_terminal():
    """It opens, answers keys, hands over to the 3D graph and back, and cleans up."""
    pty = pytest.importorskip("pty")
    pid, fd = pty.fork()
    if pid == 0:
        os.environ.update(TERM="xterm-256color", COLUMNS="90", LINES="24")
        os.execv(sys.executable, [sys.executable, "-m", "dv.main", "examples/links.csv", "tui"])
    # Each is sent once the text before it has appeared.
    steps = [(b"SQL or command", b"4"), (b"GRAPH 3D", b"\x1b[A"), (b"Press", b"\r"),
             (b"wheel", b"q"), (b"Press", b"\x1b"), (None, b"q")]
    out, since, give_up = b"", 0, time.monotonic() + 30
    try:
        while time.monotonic() < give_up:
            if select.select([fd], [], [], 0.3)[0]:
                try:
                    chunk = os.read(fd, 65536)
                except OSError:
                    break
                if not chunk:
                    break
                out += chunk
            if steps and (steps[0][0] is None or steps[0][0] in out[since:]):
                since = len(out)
                os.write(fd, steps.pop(0)[1])
    finally:
        os.close(fd)
        _, status = os.waitpid(pid, 0)
    assert not steps and os.waitstatus_to_exitcode(status) == 0, out[-2000:]
    assert out.count(b"\x1b[?1049h") == out.count(b"\x1b[?1049l") == 3
    assert out.rstrip().endswith(b"\x1b[?1049l") and b"Traceback" not in out


def test_the_dark_screen_shows_behind_everything(start, monkeypatch):
    """A colour that ends must return to the screen's own, or the terminal's shows through."""
    monkeypatch.setattr(console, "_color_system", ColorSystem.TRUECOLOR)
    tui = start(EXPENSES)
    for tab in "12345?":
        press(tui, tab)
        for row in tui.draw():
            assert re.match(r"\x1b\[38;2;[\d;]+;48;2;", row)
            assert not re.search(r"\x1b\[0m(?!\x1b\[38;2;[\d;]+;48;2;)", row), (tab, row)
            assert cell_len(ANSI_RE.sub("", row)) == tui.width


def test_clicks_land_on_what_is_drawn_there(start):
    tui = start(EXPENSES)
    rows = press(tui).split("\n")
    y = next(i for i, r in enumerate(rows) if r.split()[1:2] == ["3"])
    press(tui, ("press", rows[y].index("card") if "card" in rows[y] else rows[y].index("cash"), y))
    assert tui.row == 2 and tui.columns[tui.col].name == "method"
    assert "ROW 3/44  method: TEXT" in press(tui)
    rows = press(tui, "4").split("\n")
    y = next(i for i, r in enumerate(rows) if "TREEMAP" in r)
    press(tui, ("press", 4, y))
    assert CHARTS[tui.chart][0] == "Treemap"


@pytest.mark.parametrize("width", [40, 70, 80, 200])
def test_calendar_puts_months_that_do_not_fit_below(width, monkeypatch):
    monkeypatch.setattr(console, "_width", width)
    out = runner.invoke(app, [EXPENSES, "calendar", "--date", "date"]).output.split("\n")
    assert all(cell_len(line) <= width for line in out)
    assert sum(m in " ".join(out) for m in ("Jan", "Feb", "Mar", "Apr", "May", "Jun")) == 6
    days = [line[:3] for line in out if line[:3] in ("Mon", "Tue", "Sun")]
    blocks = sum("Jan" in x or (x.startswith("     ") and x.strip()[:3].isalpha()) for x in out)
    assert days == ["Mon", "Tue", "Sun"] * blocks

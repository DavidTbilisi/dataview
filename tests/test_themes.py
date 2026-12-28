"""Switching colours: the choice lasts, and nothing keeps the ones before."""

import re
import subprocess
import sys

import pytest
from rich.color import ColorSystem

from dv.core.errors import DvError
from dv.render.colour import DEFAULT, THEMES, hue
from dv.render.theme import console, set_theme
from tests.test_cli import CASES, EXPENSES, app, run, runner
from tests.test_tui import press, start  # noqa: F401  (a fixture)


@pytest.fixture(autouse=True)
def _back_to_default():
    yield
    set_theme(DEFAULT)


def colours(text: str) -> set[tuple[int, ...]]:
    return {tuple(map(int, c)) for c in re.findall(r"[34]8;2;(\d+);(\d+);(\d+)", text)}


def test_a_choice_lasts_and_a_wrong_name_changes_nothing():
    run([EXPENSES, "themes", "NEON"])
    set_theme(DEFAULT)
    run([EXPENSES, "bar", "category"])          # reads the saved choice
    assert hue == THEMES["neon"]
    with pytest.raises(DvError, match="No theme called"):
        runner.invoke(app, [EXPENSES, "themes", "pink"], catch_exceptions=False)
    run([EXPENSES, "bar", "category"])
    assert hue == THEMES["neon"]


def test_no_file_is_needed():
    for args in (["themes"], ["themes", "green"], ["--ascii", "themes"]):
        done = subprocess.run([sys.executable, "-m", "dv.main", *args], capture_output=True,
                              text=True, stdin=subprocess.DEVNULL)
        assert done.returncode == 0 and "amber" in done.stdout, done.stderr
    assert "o green" in done.stdout


def test_a_damaged_choice_is_ignored(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    (tmp_path / "dv").mkdir()
    (tmp_path / "dv" / "theme").write_bytes(b"\xff\xfe")
    run([EXPENSES, "bar", "category"])
    assert hue == THEMES[DEFAULT]


@pytest.mark.parametrize("argv", [[f, *rest] for name, f, rest in CASES if name != "themes"],
                         ids=[name for name, _, _ in CASES if name != "themes"])
def test_no_command_keeps_the_colours_of_the_theme_before(argv, monkeypatch):
    """A colour copied at import time would show up here."""
    monkeypatch.setattr(console, "_color_system", ColorSystem.TRUECOLOR)
    seen = []
    for name in ("amber", "blue"):
        run([EXPENSES, "themes", name])
        seen.append(colours(runner.invoke(app, argv).output))
    assert seen[1] and not {c for c in seen[0] & seen[1] if len(set(c)) > 1}


def test_t_recolours_the_open_screen(start, monkeypatch):  # noqa: F811
    monkeypatch.setattr(console, "_color_system", ColorSystem.TRUECOLOR)
    set_theme(DEFAULT)
    tui = start(EXPENSES)
    for tab in "1234":
        before = colours("\n".join((press(tui, tab), *tui.draw())))
        assert "Theme: " in press(tui, "t")
        assert not before & colours("\n".join(tui.draw())), tab
    assert hue == THEMES[DEFAULT]               # once round all of them
    press(tui, ":", "themes neon", "\r")
    assert hue == THEMES["neon"]
    assert "No theme called" in press(tui, ":", "themes pink", "\r")

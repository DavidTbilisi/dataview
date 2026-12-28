"""Switching colours: the choice lasts, and nothing keeps the ones before."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from rich.color import ColorSystem

from dv.core.config import save_theme
from dv.core.errors import DvError
from dv.render.colour import DEFAULT, THEMES, contrast, hue, on
from dv.render.theme import console, set_theme
from tests.test_cli import CASES, EXPENSES, EXPENSES_ABS, app, run, runner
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


def ocean(text: str) -> None:
    path = Path(os.environ["XDG_CONFIG_HOME"]) / "dv" / "themes.yml"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text)


def test_flag_then_project_then_choice(tmp_path, monkeypatch):
    run([EXPENSES_ABS, "themes", "green"])
    (tmp_path / ".dv.yml").write_text("theme: neon\n")
    monkeypatch.chdir(tmp_path)
    run([EXPENSES_ABS, "schema"])
    assert hue == THEMES["neon"]
    run(["--theme", "Blue", EXPENSES_ABS, "schema"])
    assert hue == THEMES["blue"]
    assert "sets theme: neon" in runner.invoke(app, [EXPENSES_ABS, "themes", "light"]).output


def test_own_theme_changes_only_what_it_names():
    ocean('Ocean:\n  base: blue\n  paper: "#d8f0ff"\n  named: {cyan: "40e0d0"}\n')
    assert "ocean" in run([EXPENSES, "themes", "ocean"]).output
    run([EXPENSES, "schema"])
    assert hue.paper == (0xd8, 0xf0, 0xff) and hue.accent == (0x40, 0xe0, 0xd0)
    assert hue.series == THEMES["blue"].series and hue.named["red"] == THEMES["blue"].named["red"]


@pytest.mark.parametrize("text,said", [
    ("x: {paper: }", "paper in theme 'x' is not a colour"),
    ("x: {papr: '#ffffff'}", "Unknown setting papr"),
    ("x: {series: ['#ffffff']}", "must be a list"),
    ("x: {sky: ['#ffffff', '#ffffff', '#ffffff']}", "must be a list of 2 colours"),
    ("x: {named: {pink: '#ffffff'}}", "must map any of"),
    ("x: {base: pink}", "no such base"),
    ("x: 3", "must be a mapping"),
    ("neon: {paper: '#ffffff'}", "built-in"),
])
def test_a_mistake_in_an_own_theme_is_explained_and_harmless(text, said):
    ocean(text)
    with pytest.raises(DvError) as e:
        runner.invoke(app, ["--theme", "x", EXPENSES, "schema"], catch_exceptions=False)
    assert said in e.value.message
    save_theme("x")                             # picked earlier, broken since
    assert "using amber" in run([EXPENSES, "schema"]).output
    assert hue == THEMES[DEFAULT]


@pytest.mark.parametrize("name", THEMES)
def test_text_can_be_read_in_every_theme(name):
    set_theme(name)
    for back in (hue.night, hue.lit):
        assert contrast(hue.paper, back) >= 7 and contrast(hue.grey, back) >= 3.5
        assert all(contrast(c, back) >= 3 for c in [*hue.named.values(), *hue.series])
    assert contrast(hue.paper, hue.bar) >= 4.5 and contrast(hue.glow, hue.found) >= 4.5
    for fill in [*hue.named.values(), *hue.series, *hue.heat, hue.glow]:
        assert contrast(on(fill), fill) >= 3.5


def test_html_report_wears_the_theme(tmp_path):
    out = tmp_path / "r.html"
    run(["--theme", "light", EXPENSES, "export-html", str(out)])
    assert "background: rgb(250,245,232); color: rgb(44,36,28)" in out.read_text()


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
    for tab in "12345":
        before = colours("\n".join((press(tui, tab), *tui.draw())))
        assert "Theme: " in press(tui, "t")
        assert not before & colours("\n".join(tui.draw())), tab
    assert hue == THEMES[DEFAULT]               # once round all of them
    press(tui, ":", "themes neon", "\r")
    assert hue == THEMES["neon"]
    assert "No theme called" in press(tui, ":", "themes pink", "\r")

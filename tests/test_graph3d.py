"""The 3D graph: layout, projection, and the interactive view on a real terminal."""

import os
import re
import select
import subprocess
import sys
import time
from math import dist

import pytest

from dv.render.graph import groups
from dv.render.graph3d import Scene, View, _under, cells, frame, painted, place, turned
from dv.render.screen import events
from dv.render.theme import set_charset

CLUSTERS = [(f"{g}{i}", f"{g}{j}") for g in "ab" for i in range(5) for j in range(i)]
NODES = [f"{g}{i}" for g in "ab" for i in range(5)]


@pytest.fixture(params=[False, True], ids=["ascii", "unicode"])
def unicode_on(request):
    set_charset(request.param)
    yield request.param
    set_charset(False)


def test_linked_nodes_end_up_together():
    p = place(NODES, [*CLUSTERS, ("a0", "b0")])
    inside = [dist(p[a], p[b]) for a, b in CLUSTERS]
    between = [dist(p[f"a{i}"], p[f"b{j}"]) for i in range(1, 5) for j in range(1, 5)]
    assert max(inside) < min(between)
    assert max(dist(v, (0, 0, 0)) for v in p.values()) == pytest.approx(1)
    assert p == place(NODES, [*CLUSTERS, ("a0", "b0")])


def test_single_node_linked_to_itself():
    assert place(["a"], [("a", "a")])["a"] == pytest.approx((0, 0, 0))


def test_turning_keeps_distances():
    a, b = (0.3, -0.2, 0.9), (-0.5, 0.1, 0.4)
    assert dist(turned(a, 1.1, 0.6), turned(b, 1.1, 0.6)) == pytest.approx(dist(a, b))


def test_every_node_stays_in_view(unicode_on):
    p = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, -0.8, 0.6)}
    scene = Scene(p, [("x", "y")])
    for step in range(12):
        view = View(yaw=step / 2, pitch=step / 4 - 1.5)
        lines = frame(scene, 60, 20, view)
        assert len(lines) == 20 and all(len(line) <= 60 for line in lines)
        text = "\n".join(line.plain for line in lines)
        assert unicode_on or (text.isascii() and text.count("o") >= 2)        # two may line up
        drawn, where = cells(scene, 60, 20, view)
        for col, row, _ in where.values():
            assert 0 <= row < 20 and 0 <= col < 60 and (row, col) in drawn


def test_zoomed_in_lines_are_clipped(unicode_on):
    scene = Scene({"x": (-1.0, 0.0, 0.0), "y": (1.0, 0.0, 0.0)}, [("x", "y")])
    lines = frame(scene, 40, 10, View(yaw=0, pitch=0, zoom=5))
    assert len(lines) == 10 and any(line.plain.strip() for line in lines)


def test_groups_are_the_clusters():
    g = groups(NODES, [*CLUSTERS, ("a0", "b0")])
    assert len({g[f"a{i}"] for i in range(5)}) == 1 and len(set(g.values())) == 2


def test_choosing_a_node_labels_only_what_it_touches(unicode_on):
    scene = Scene({"left": (-0.8, 0, 0), "mid": (0, 0.5, 0), "far": (0.6, -0.8, 0)},
                  [("left", "mid")])
    text = "\n".join(line.plain for line in frame(scene, 80, 24, View(yaw=0, chosen="left")))
    assert "left" in text and "mid" in text and "far" not in text


def test_clicking_a_node_finds_it():
    scene = Scene({"a": (-0.9, 0, 0), "b": (0.9, 0, 0)}, [("a", "b")])
    _, where = cells(scene, 80, 24, View(yaw=0, pitch=0))
    col, row, _ = where["b"]
    assert _under(where, col, row) == "b"
    assert _under(where, 0, 0) is None


def test_names_cannot_send_control_codes_and_wide_ones_keep_the_row_width():
    from rich.cells import cell_len
    scene = Scene({"\x1b[2Jbad": (-0.5, 0, 0), "日本語": (0.5, 0, 0)}, [])
    drawn, _ = cells(scene, 60, 16, View(yaw=0, pitch=0), backdrop=True)
    for row in painted(drawn, 60, 16):
        assert "\x1b[2J" not in row
        assert cell_len(re.sub(r"\x1b\[[\d;]*m", "", row)) == 60


def test_a_pipe_gets_one_still_frame():
    r = subprocess.run([sys.executable, "-m", "dv.main", "examples/links.csv", "graph", "--3d"],
                       capture_output=True, text=True, timeout=30,
                       env={**os.environ, "FORCE_COLOR": "1"})
    assert r.returncode == 0 and "\x1b[?1049h" not in r.stdout
    assert "Statistics" in r.stdout and "target" in r.stdout


def test_events():
    assert events(b"\x1b[A+\x1bODq") == (["up", "+", "left", "q"], b"")
    assert events(b"\x1b[<0;5;7M\x1b[<32;6;7M\x1b[<0;6;7m\x1b[<64;1;1M\x1b[<65;1;1M") == (
        [("press", 4, 6), ("drag", 5, 6), ("release", 5, 6), ("in", 0, 0), ("out", 0, 0)], b"")
    # A report cut in half by the read is finished by the next one.
    assert events(b"q\x1b[<0;5") == (["q"], b"\x1b[<0;5")
    assert events("é日".encode()) == (["é", "日"], b"")
    assert events("é日".encode()[:-1]) == (["é"], "日".encode()[:-1])
    assert events(b"\x1b[5~\x1b[1;2C\x1b[H\x1b[99~\x7f") == (
        ["pageup", "shift-right", "home", "\x7f"], b"")


# The child replaces itself at once, so the threads pytest holds cannot deadlock it.
@pytest.mark.filterwarnings("ignore:.*forkpty:DeprecationWarning")
def test_interactive_view_turns_and_quits():
    """Run on a real pseudo-terminal: it animates, takes keys, and cleans up."""
    pty = pytest.importorskip("pty")
    pid, fd = pty.fork()
    if pid == 0:
        os.environ.update(TERM="xterm-256color", COLUMNS="80", LINES="24")
        os.execv(sys.executable, [sys.executable, "-m", "dv.main",
                                  "examples/links.csv", "graph", "--3d"])
    out, sent, give_up = b"", False, time.monotonic() + 20
    try:
        while time.monotonic() < give_up:
            if select.select([fd], [], [], 0.2)[0]:
                try:
                    chunk = os.read(fd, 65536)
                except OSError:         # Linux reports the far end closing this way
                    break
                if not chunk:
                    break
                out += chunk
            if not sent and out.count(b"\x1b[?2026h") >= 3:      # three frames drawn unprompted
                os.write(fd, b"\x1b[A\x1b[C+\t\x1b[<0;9;9M\x1b[<32;12;9M"
                             b"\x1b[<0;12;9m\x1b[<64;9;9Mq")
                sent = True
    finally:
        os.close(fd)
        _, status = os.waitpid(pid, 0)
    assert sent and os.waitstatus_to_exitcode(status) == 0, out[-2000:]
    assert b"\x1b[?1049h" in out and b"\x1b[?1049l" in out      # alternate screen, and back
    assert b"\x1b[?1002h" in out and b"\x1b[?1002l" in out      # mouse on, and off again
    assert b"\x1b[?25h" in out                                 # cursor shown again

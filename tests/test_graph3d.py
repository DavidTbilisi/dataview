"""The 3D graph: layout, projection, and the interactive view on a real terminal."""

import os
import select
import subprocess
import sys
import time
from math import dist

import pytest

from dv.render.graph3d import frame, keys, place, turned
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
    for step in range(12):
        lines = frame(p, [("x", "y")], 60, 20, yaw=step / 2, pitch=step / 4 - 1.5)
        assert len(lines) == 20 and all(len(line) <= 60 for line in lines)
        text = "\n".join(line.plain for line in lines)
        assert text.count("●" if unicode_on else "o") >= 2      # two may line up
        assert unicode_on or text.isascii()


def test_zoomed_in_lines_are_clipped(unicode_on):
    lines = frame({"x": (-1.0, 0.0, 0.0), "y": (1.0, 0.0, 0.0)}, [("x", "y")], 40, 10, zoom=5)
    assert len(lines) == 10 and any(line.plain.strip() for line in lines)


def test_a_pipe_gets_one_still_frame():
    r = subprocess.run([sys.executable, "-m", "dv.main", "examples/links.csv", "graph", "--3d"],
                       capture_output=True, text=True, timeout=30,
                       env={**os.environ, "FORCE_COLOR": "1"})
    assert r.returncode == 0 and "\x1b[?1049h" not in r.stdout
    assert "Statistics" in r.stdout and "target" in r.stdout


def test_keys():
    assert keys(b"\x1b[A+\x1bODq") == ["up", "+", "left", "q"]


# The child replaces itself at once, so the threads pytest holds cannot deadlock it.
@pytest.mark.filterwarnings("ignore:.*forkpty:DeprecationWarning")
def test_interactive_view_turns_and_quits():
    """Run on a real pseudo-terminal: it animates, takes keys, and cleans up."""
    pty = pytest.importorskip("pty")
    pid, fd = pty.fork()
    if pid == 0:
        os.environ.update(TERM="xterm-256color", COLUMNS="80", LINES="24")
        os.execv(sys.executable, [sys.executable, "-m", "dv.main", "--unicode",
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
            if not sent and out.count(b"q quit") >= 3:      # three frames drawn unprompted
                os.write(fd, b"\x1b[A\x1b[C+q")
                sent = True
    finally:
        os.close(fd)
        _, status = os.waitpid(pid, 0)
    assert sent and os.waitstatus_to_exitcode(status) == 0, out[-2000:]
    assert b"\x1b[?1049h" in out and b"\x1b[?1049l" in out      # alternate screen, and back
    assert b"\x1b[?25h" in out                                 # cursor shown again

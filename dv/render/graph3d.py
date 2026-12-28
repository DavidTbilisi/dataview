"""The graph as a turning 3D shape, for seeing clusters rather than tracing links.

Linked nodes pull together and all nodes push apart, which leaves groups as
clumps in space. Where a keyboard is attached the view turns and takes keys;
otherwise - piped, recorded, or on Windows - one still frame is printed.
"""

import os
import select
import time
from contextlib import contextmanager, suppress
from math import cos, pi, sin, sqrt

from rich.live import Live
from rich.markup import escape
from rich.text import Text

from dv.core.graph import Graph
from dv.render.common import section
from dv.render.graph import emit_graph, graph_summary, short_name
from dv.render.theme import charset, console

Point = tuple[float, float, float]

_CAMERA = 3.0                       # distance from the centre of a shape of radius 1
_FRAME = 1 / 20
_MAX_LABELS = 20
_LINE = ("dim", "default", "bold")                      # far, middle, near
_TARGET = ("dim green", "green", "bold green")
_NODE = ("dim cyan", "cyan", "bold cyan")
# Bit of each dot in a braille cell, by row then column.
_DOTS = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))
_KEYS = {b"\x1b[A": "up", b"\x1b[B": "down", b"\x1b[C": "right", b"\x1b[D": "left",
         b"\x1bOA": "up", b"\x1bOB": "down", b"\x1bOC": "right", b"\x1bOD": "left"}


def place(nodes: list[str], links: list[tuple[str, str]]) -> dict[str, Point]:
    """Settle the nodes in space, within a sphere of radius 1.

    Starts evenly spread over a sphere rather than at random, so the same file
    always gives the same shape.
    """
    n = len(nodes)
    index = {name: i for i, name in enumerate(nodes)}
    pairs = {(index[a], index[b]) for a, b in links if a != b}
    pos = []
    for i in range(n):
        y = 1 - 2 * (i + 0.5) / n
        r, turn = sqrt(1 - y * y), i * pi * (3 - sqrt(5))
        pos.append([r * cos(turn), y, r * sin(turn)])

    # shortcut: compares every pair of nodes, so large --limit values get fewer
    # rounds and a rougher shape; use a Barnes-Hut tree if thousands are needed.
    rounds = max(20, min(200, 600_000 // max(1, n * n)))
    ideal = 1.6 / max(1, n) ** (1 / 3)
    for step in range(rounds):
        force = [[-1.5 * c for c in p] for p in pos]    # keeps separate groups close
        for i in range(n):
            xi, yi, zi = pos[i]
            fi = force[i]
            for j in range(i):
                dx, dy, dz = xi - pos[j][0], yi - pos[j][1], zi - pos[j][2]
                push = ideal * ideal / (dx * dx + dy * dy + dz * dz + 1e-6)
                fj = force[j]
                fi[0] += dx * push
                fi[1] += dy * push
                fi[2] += dz * push
                fj[0] -= dx * push
                fj[1] -= dy * push
                fj[2] -= dz * push
        for i, j in pairs:
            d = [a - b for a, b in zip(pos[i], pos[j], strict=True)]
            pull = sqrt(sum(c * c for c in d)) / ideal
            for k in range(3):
                force[i][k] -= d[k] * pull
                force[j][k] += d[k] * pull
        most = 0.2 * (1 - step / rounds)                # settle by moving less each round
        for p, f in zip(pos, force, strict=True):
            size = sqrt(sum(c * c for c in f)) or 1.0
            for k in range(3):
                p[k] += f[k] / size * min(size, most)

    centre = [sum(p[k] for p in pos) / n for k in range(3)]
    pos = [[c - m for c, m in zip(p, centre, strict=True)] for p in pos]
    radius = max(sqrt(sum(c * c for c in p)) for p in pos) or 1.0
    return {name: (p[0] / radius, p[1] / radius, p[2] / radius)
            for name, p in zip(nodes, pos, strict=True)}


def turned(p: Point, yaw: float, pitch: float) -> Point:
    """Rotate about the vertical axis, then tilt. +z faces the viewer."""
    x, y, z = p
    x, z = x * cos(yaw) + z * sin(yaw), z * cos(yaw) - x * sin(yaw)
    return x, y * cos(pitch) - z * sin(pitch), z * cos(pitch) + y * sin(pitch)


def _level(z: float) -> int:
    return 0 if z < -0.33 else 1 if z < 0.33 else 2


def frame(points: dict[str, Point], links: list[tuple[str, str]], width: int, height: int,
          yaw: float = 0.0, pitch: float = 0.0, zoom: float = 1.0,
          focus: str | None = None) -> list[Text]:
    """Draw one view as `height` lines of at most `width` characters."""
    fine = charset().name != "ascii"
    across, down = width * 2, height * 4            # dots, which are roughly square
    # At the edge of the sphere, perspective enlarges by at most ~1.06.
    scale = zoom * min(across, down) / 2 * 0.9
    spots = {}
    for name, p in points.items():
        x, y, z = turned(p, yaw, pitch)
        near = _CAMERA / (_CAMERA - z)
        spots[name] = across / 2 + x * near * scale, down / 2 - y * near * scale, z

    dots: dict[tuple[int, int], int] = {}
    nearest: dict[tuple[int, int], tuple[float, str]] = {}
    for a, b in links:
        (x0, y0, z0), (x1, y1, z1) = spots[a], spots[b]
        steps = max(1, int(max(abs(x1 - x0), abs(y1 - y0))))
        for i in range(steps + 1):
            f = i / steps
            x, y, z = int(x0 + (x1 - x0) * f), int(y0 + (y1 - y0) * f), z0 + (z1 - z0) * f
            if not (0 <= x < across and 0 <= y < down):
                continue
            cell = y // 4, x // 2
            dots[cell] = dots.get(cell, 0) | _DOTS[y % 4][x % 2]
            if cell not in nearest or z > nearest[cell][0]:
                nearest[cell] = z, (_TARGET if f > 0.7 else _LINE)[_level(z)]
    cells = {cell: (chr(0x2800 + mask) if fine else ".:*"[_level(nearest[cell][0])],
                    nearest[cell][1]) for cell, mask in dots.items()}

    front = sorted(spots, key=lambda n: (n != focus, -spots[n][2]))
    taken = set()
    for name in reversed(front):                    # nearest drawn last, on top
        x, y, z = spots[name]
        cell = int(y // 4), int(x // 2)
        if 0 <= cell[0] < height and 0 <= cell[1] < width:
            cells[cell] = ("●" if fine else "o",
                           "bold yellow" if name == focus else _NODE[_level(z)])
            taken.add(cell)
    labels = 0
    for name in front:
        x, y, z = spots[name]
        row, col = int(y // 4), int(x // 2)
        text = short_name(name)
        if labels == _MAX_LABELS or not (0 <= row < height and 0 <= col < width):
            continue
        for start in (col + 2, col - 1 - len(text)):        # right of the node, else left
            room = {(row, c) for c in range(start - 1, start + len(text) + 1)} - {(row, col)}
            if start >= 0 and start + len(text) <= width and not room & taken:
                style = "bold yellow" if name == focus else _NODE[_level(z)]
                cells |= {(row, start + i): (ch, style) for i, ch in enumerate(text)}
                taken |= room
                labels += 1
                break

    lines = []
    for r in range(height):
        line = Text(no_wrap=True, overflow="crop")
        for c in range(width):
            line.append(*cells.get((r, c), (" ", None)))
        line.rstrip()
        lines.append(line)
    return lines


@contextmanager
def _keyboard():
    """Yield a function giving the keys pressed within a time, or None without a terminal.

    Reads the terminal itself rather than stdin, which may be carrying the data.
    """
    try:
        import termios
        import tty
        fd = os.open("/dev/tty", os.O_RDONLY)
    except (ImportError, OSError):
        yield None
        return
    try:
        before = termios.tcgetattr(fd)
        tty.setcbreak(fd)
        try:
            yield lambda wait: os.read(fd, 64) if select.select([fd], [], [], wait)[0] else b""
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, before)
    finally:
        os.close(fd)


def keys(data: bytes) -> list[str]:
    """Split raw input into arrow names and single characters."""
    out = []
    while data:
        arrow = _KEYS.get(data[:3])
        out.append(arrow or chr(data[0]))
        data = data[3 if arrow else 1:]
    return out


def _turn(points, links, focus, read) -> None:
    """Redraw until q is pressed."""
    yaw, pitch, zoom, moving = 0.0, 0.35, 1.0, True
    tips = " arrows turn   + - zoom   space pause   q quit   green end = target"
    with Live(console=console, screen=True, auto_refresh=False) as live:
        while True:
            began = time.monotonic()
            width, height = console.size
            lines = frame(points, links, width, max(1, height - 1), yaw, pitch, zoom, focus)
            lines.append(Text(tips, style="dim", no_wrap=True, overflow="crop"))
            live.update(Text("\n").join(lines), refresh=True)
            for key in keys(read(max(0.0, _FRAME - (time.monotonic() - began)))):
                if key in ("q", "Q"):
                    return
                if key == " ":
                    moving = not moving
                elif key in ("left", "right"):
                    yaw += 0.15 if key == "right" else -0.15
                    moving = False
                elif key in ("up", "down"):
                    pitch = max(-pi / 2, min(pi / 2, pitch + (0.15 if key == "up" else -0.15)))
                elif key in ("+", "="):
                    zoom = min(5.0, zoom * 1.15)
                elif key in ("-", "_"):
                    zoom = max(0.3, zoom / 1.15)
            if moving:
                yaw += 0.03


def render_graph3d(graph: Graph, title: str) -> None:
    if emit_graph(graph):
        return
    links = [(a, b) for a, b, _ in graph.links]
    points = place(graph.nodes, links)
    # The file itself, not console.is_terminal: FORCE_COLOR makes that true in a pipe.
    if console.file.isatty() and not console.is_dumb_terminal:
        with _keyboard() as read:
            if read:
                with suppress(KeyboardInterrupt):       # Ctrl-C also closes the view
                    _turn(points, links, graph.focus, read)
                return

    section(escape(title))
    for line in frame(points, links, min(100, (console.width or 80) - 2), 24,
                      yaw=0.5, pitch=0.35, focus=graph.focus):
        console.print(Text("  ") + line)
    console.print("\n  [dim]The green end of a link is its target.[/dim]\n")
    graph_summary(graph)

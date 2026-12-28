"""The graph as a turning 3D shape, for seeing clusters rather than tracing links.

Linked nodes pull together and all nodes push apart, which leaves groups as
clumps in space. Nodes are lit spheres, two pixels to a character; links are
braille lines that brighten towards their target. Where a keyboard is attached
the view moves and takes keys and the mouse; otherwise - piped, recorded, or on
Windows - one still frame is printed.
"""

import os
import re
import select
import time
from collections import defaultdict
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from functools import lru_cache
from math import cos, exp, pi, sin, sqrt

from rich.cells import cell_len
from rich.color import Color, ColorSystem
from rich.markup import escape
from rich.text import Text

from dv.core.graph import Graph
from dv.render.colour import NIGHT, PAPER, RGB, SERIES, mix, on, style
from dv.render.common import section
from dv.render.graph import emit_graph, graph_summary, groups, short_name
from dv.render.theme import charset, console

Point = tuple[float, float, float]
Cell = tuple[str, RGB | None, RGB | None, bool]     # character, colour, background, bold

_CAMERA = 3.0                       # distance from the centre of a shape of radius 1
_FRAME = 1 / 30
_MAX_LABELS = 30
_SKY = (20, 26, 48), (6, 8, 16)     # background, top to bottom
_CHOSEN: RGB = (255, 214, 90)
_LIGHT = (-0.45, 0.6, 0.66)
# Bit of each dot in a braille cell, by row then column.
_DOTS = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))
_INPUT = re.compile(rb"\x1b\[<(\d+);(\d+);(\d+)([Mm])|\x1b[\[O]([ABCDZ])|(.)", re.DOTALL)
_UNFINISHED = re.compile(rb"\x1b(\[(<[\d;]*)?|O)?$")
_NAMES = {b"A": "up", b"B": "down", b"C": "right", b"D": "left", b"Z": "back"}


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


@dataclass
class Scene:
    points: dict[str, Point]
    links: list[tuple[str, str]]
    colour: dict[str, RGB] = field(init=False)
    size: dict[str, float] = field(init=False)
    leads: dict[str, list[str]] = field(init=False)
    comes: dict[str, list[str]] = field(init=False)

    def __post_init__(self):
        self.leads, self.comes = defaultdict(list), defaultdict(list)
        for a, b in self.links:
            self.leads[a].append(b)
            self.comes[b].append(a)
        count = {n: len(self.leads[n]) + len(self.comes[n]) for n in self.points}
        most = max(count.values(), default=0) or 1
        # Smaller in a crowd, larger when well connected.
        base = 0.105 / max(1.0, len(self.points) / 12) ** 0.4
        self.size = {n: base * (0.55 + 0.75 * sqrt(c / most)) for n, c in count.items()}
        self.colour = {n: SERIES[g % len(SERIES)]
                       for n, g in groups(list(self.points), self.links).items()}


@dataclass
class View:
    yaw: float = 0.5
    pitch: float = 0.35
    zoom: float = 1.0
    chosen: str | None = None
    labels: bool = True
    clock: float | None = None      # seconds, for the pulses; None draws none


@lru_cache(maxsize=2048)
def _ball(quarters: int, colour: RGB, keep: int) -> list[tuple[int, int, RGB, float, float]]:
    """A lit sphere of this radius in quarter pixels, keeping `keep` 24ths of its colour.

    Gives each pixel's x, y, colour, how much of it is covered, and its height
    towards the viewer.
    """
    radius, out = quarters / 4, []
    reach = int(radius + 1)
    for dy in range(-reach, reach + 1):
        for dx in range(-reach, reach + 1):
            away = sqrt(dx * dx + dy * dy)
            cover = min(1.0, radius - away + 0.5)
            if cover <= 0:
                continue
            nx, ny = dx / radius, -dy / radius
            nz = sqrt(max(0.0, 1 - nx * nx - ny * ny))
            lit = max(0.0, nx * _LIGHT[0] + ny * _LIGHT[1] + nz * _LIGHT[2])
            light, shine = 0.28 + 0.8 * lit, lit ** 18 * 0.75
            shade = tuple(min(255, c * light + (255 - c * light) * shine) for c in colour)
            out.append((dx, dy, mix(NIGHT, shade, keep / 24), cover, nz))
    return out


def turned(p: Point, yaw: float, pitch: float) -> Point:
    """Rotate about the vertical axis, then tilt. +z faces the viewer."""
    x, y, z = p
    x, z = x * cos(yaw) + z * sin(yaw), z * cos(yaw) - x * sin(yaw)
    return x, y * cos(pitch) - z * sin(pitch), z * cos(pitch) + y * sin(pitch)


def cells(scene: Scene, width: int, height: int, view: View, backdrop: bool = False,
          ) -> tuple[dict[tuple[int, int], Cell], dict[str, tuple[float, float, float]]]:
    """Everything drawn, by (row, column), and each node's column, row and radius."""
    fine = charset().name != "ascii"
    across, down = width * 2, height * 4            # dots, which are roughly square
    # At the edge of the sphere, perspective enlarges by at most ~1.06.
    scale = view.zoom * min(across, down) / 2 * 0.86
    sky = [mix(*_SKY, r / max(1, height - 1)) if backdrop else NIGHT for r in range(height)]
    spots, radius = {}, {}
    for name, p in scene.points.items():
        x, y, z = turned(p, view.yaw, view.pitch)
        near = _CAMERA / (_CAMERA - z)
        spots[name] = across / 2 + x * near * scale, down / 2 - y * near * scale, z
        # In pixels, which are two dots; kept visible, and never the whole screen.
        radius[name] = max(1.0, min(height * 0.22, scene.size[name] * near * scale / 2))

    chosen = view.chosen
    beside = {chosen, *scene.leads.get(chosen, ()), *scene.comes.get(chosen, ())}

    def faded(name: str) -> float:
        """How much of its colour is left at this depth, less if something else is chosen."""
        depth = 0.45 + 0.55 * (spots[name][2] + 1) / 2
        return depth if chosen is None or name in beside else depth * 0.3

    # Spheres on pixels of half a character, nearest first so hidden ones cost little.
    pixels: dict[tuple[int, int], RGB] = {}
    depths: dict[tuple[int, int], float] = {}       # of the nearest surface in each cell
    # What is chosen shows through anything in front of it.
    for name in sorted(spots, key=lambda n: (chosen is not None and n not in beside,
                                             -spots[n][2])):
        x, y, z = spots[name]
        px, py, r = int(x // 2), int(y // 2), radius[name]
        if not (-r <= px < width + r and -r <= py < height * 2 + r):
            continue
        colour = _CHOSEN if name == chosen else scene.colour[name]
        for dx, dy, shade, cover, nz in _ball(round(r * 4), colour, round(faded(name) * 24)):
            at = py + dy, px + dx
            if at in pixels or not (0 <= at[0] < height * 2 and 0 <= at[1] < width):
                continue
            cell = at[0] // 2, at[1]
            if cover < 1:
                if cover < 0.5 and not backdrop:
                    continue
                shade = mix(sky[cell[0]], shade, cover)
            pixels[at] = shade
            depths[cell] = max(depths.get(cell, -9), z + nz * scene.size[name])

    dots: dict[tuple[int, int], int] = {}
    nearest: dict[tuple[int, int], tuple[float, RGB]] = {}
    for a, b in scene.links:
        (x0, y0, z0), (x1, y1, z1) = spots[a], spots[b]
        steps = max(1, int(max(abs(x1 - x0), abs(y1 - y0))))
        start, end = scene.colour[a], scene.colour[b]
        dimmed = 0.15 if chosen is not None and chosen not in (a, b) else 1.0
        first, last = 0, steps
        flat = abs(x1 - x0) > abs(y1 - y0)
        if steps > across + down:                   # zoomed far in: skip most of what is outside
            inside = [i for i in range(0, steps + 1, 8)
                      if -8 <= x0 + (x1 - x0) * i / steps < across + 8
                      and -8 <= y0 + (y1 - y0) * i / steps < down + 8]
            if not inside:
                continue
            first, last = max(0, inside[0] - 8), min(steps, inside[-1] + 8)
        for i in range(first, last + 1):
            f = i / steps
            x, y, z = int(x0 + (x1 - x0) * f), int(y0 + (y1 - y0) * f), z0 + (z1 - z0) * f
            if not (0 <= x < across and 0 <= y < down):
                continue
            cell = y // 4, x // 2
            if z < depths.get(cell, -9):
                continue
            dots[cell] = dots.get(cell, 0) | _DOTS[y % 4][x % 2]
            if flat and y % 4 < 3:                  # two dots thick
                dots[cell] |= _DOTS[y % 4 + 1][x % 2]
            elif not flat:
                dots[cell] |= _DOTS[y % 4][1 - x % 2]
            if cell not in nearest or z > nearest[cell][0]:
                strength = (0.35 + 0.65 * f) * (0.6 + 0.4 * (z + 1) / 2) * dimmed
                colour = mix(sky[cell[0]], mix(start, end, f), strength)
                if view.clock is not None and dimmed == 1:
                    # A comet head every 36 dots, with a tail behind it.
                    behind = (view.clock * 22 - i) % 36
                    colour = mix(colour, PAPER, 0.85 * exp(-behind / 3))
                nearest[cell] = z, colour

    drawn: dict[tuple[int, int], Cell] = {}
    for cell in {(r // 2, c) for r, c in pixels}:
        top, bottom = pixels.get((cell[0] * 2, cell[1])), pixels.get((cell[0] * 2 + 1, cell[1]))
        back = sky[cell[0]] if backdrop else None
        if not fine:
            continue
        if top and bottom:
            drawn[cell] = (("▀", top, bottom, False) if console.color_system else
                           ("█", top, None, False))
        else:
            drawn[cell] = ("▀", top, back, False) if top else ("▄", bottom, back, False)
    for cell, mask in dots.items():
        z, colour = nearest[cell]
        ch = chr(0x2800 + mask) if fine else ".:*"[0 if z < -0.33 else 1 if z < 0.33 else 2]
        over = pixels.get((cell[0] * 2, cell[1])) or pixels.get((cell[0] * 2 + 1, cell[1]))
        drawn[cell] = ch, colour, over if fine else None, False

    front = sorted(spots, key=lambda n: (n != chosen, -spots[n][2]))
    taken = set()
    where = {}
    for name in reversed(front):
        x, y, _ = spots[name]
        row, col, r = int(y // 4), int(x // 2), radius[name] if fine else 0
        where[name] = col, row, r
        if 0 <= row < height and 0 <= col < width:
            if not fine:
                drawn[row, col] = "o", scene.colour[name], None, True
            if chosen is None or name in beside:
                taken |= {(row, c) for c in range(int(col - r), int(col + r) + 1)}
    labels = 0
    for name in front:
        col, row, r = where[name]
        if not view.labels or labels == _MAX_LABELS or not (0 <= row < height and 0 <= col < width):
            continue
        if chosen is not None and name not in beside:
            continue
        # Written to the terminal as it is, so nothing that could be a control code.
        text = "".join(ch if ch.isprintable() else "?" for ch in short_name(name))
        long, gap = cell_len(text), int(r + 0.5) + 1
        for start in (col + gap + 1, col - gap - long):         # right of the node, else left
            room = {(row, c) for c in range(start - 1, start + long + 1)}
            if start < 0 or start + long > width or room & (taken - {(row, col)}):
                continue
            colour = mix(sky[row], mix(scene.colour[name], PAPER, 0.55), faded(name))
            at = start
            for ch in text:
                wide = cell_len(ch)
                if not wide:
                    continue
                behind = pixels.get((row * 2, at)) or pixels.get((row * 2 + 1, at))
                drawn[row, at] = (ch, _CHOSEN if name == chosen else on(behind) if behind
                                  else colour, behind if fine else None, True)
                if wide == 2:
                    drawn[row, at + 1] = "", None, None, False
                at += wide
            taken |= room
            labels += 1
            break
    return drawn, where


def frame(scene: Scene, width: int, height: int, view: View) -> list[Text]:
    """One view as `height` lines of at most `width` characters, for printing."""
    drawn, _ = cells(scene, width, height, view)
    lines = []
    for r in range(height):
        line = Text(no_wrap=True, overflow="crop")
        for c in range(width):
            ch, fore, back, bold = drawn.get((r, c), (" ", None, None, False))
            line.append(ch, style(fore, back, bold))
        line.rstrip()
        lines.append(line)
    return lines


@lru_cache(maxsize=65536)
def _codes(colour: RGB, fore: bool, system: str) -> str:
    """The escape code numbers for a colour on a terminal without 24-bit colour."""
    known = {"standard": ColorSystem.STANDARD, "256": ColorSystem.EIGHT_BIT,
             "windows": ColorSystem.WINDOWS}
    return ";".join(Color.from_rgb(*colour).downgrade(known[system]).get_ansi_codes(fore))


def painted(drawn: dict[tuple[int, int], Cell], width: int, height: int) -> list[str]:
    """Rows of characters and colour codes, writing a code only where it changes.

    Done by hand because Rich takes several times longer than a frame lasts.
    """
    system = console.color_system
    rows = []
    for r in range(height):
        sky = mix(*_SKY, r / max(1, height - 1))
        out, last = [], None
        for c in range(width):
            ch, fore, back, bold = drawn.get((r, c), (" ", None, None, False))
            look = fore, back or sky, bold
            if look != last and system:
                (fr, back_, _) = look
                codes = ["0"] + (["1"] if bold else [])
                if system == "truecolor":
                    if fr:
                        codes.append(f"38;2;{fr[0]};{fr[1]};{fr[2]}")
                    codes.append(f"48;2;{back_[0]};{back_[1]};{back_[2]}")
                else:
                    if fr:
                        codes.append(_codes(fr, True, system))
                    codes.append(_codes(back_, False, system))
                out.append(f"\x1b[{';'.join(codes)}m")
                last = look
            out.append(ch)
        rows.append("".join(out) + "\x1b[0m")
    return rows


@contextmanager
def _keyboard():
    """Yield a function giving the input that arrives within a time, or None without a terminal.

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
            yield lambda wait: os.read(fd, 4096) if select.select([fd], [], [], wait)[0] else b""
        finally:
            termios.tcsetattr(fd, termios.TCSAFLUSH, before)
    finally:
        os.close(fd)


def events(data: bytes) -> tuple[list[str | tuple[str, int, int]], bytes]:
    """Split raw input into keys and mouse actions, and what is left of an unfinished one."""
    cut = _UNFINISHED.search(data)
    rest = data[cut.start():] if cut else b""
    out: list[str | tuple[str, int, int]] = []
    for m in _INPUT.finditer(data[:len(data) - len(rest)]):
        button, x, y, ending, arrow, key = m.groups()
        if button:
            b, at = int(button), (int(x) - 1, int(y) - 1)
            if b & 64:
                out.append(("in" if b & 1 == 0 else "out", *at))
            elif b & 3 == 0:                        # left button only
                out.append(("drag" if b & 32 else "press" if ending == b"M" else "release", *at))
        else:
            out.append(_NAMES[arrow] if arrow else chr(key[0]))
    return out, rest


def _banner(drawn: dict[tuple[int, int], Cell], row: int, col: int, width: int,
            parts: list[tuple[str, RGB, bool]]) -> None:
    """Write text over the picture, cut at the edge."""
    for text, colour, bold in parts:
        for ch in text:
            wide = cell_len(ch)
            if col + wide > width:
                return
            if not wide or not ch.isprintable():
                continue
            drawn[row, col] = ch, colour, None, bold
            if wide == 2:
                drawn[row, col + 1] = "", None, None, False
            col += wide


def _explore(scene: Scene, title: str, focus: str | None, read) -> None:
    """Redraw until q is pressed."""
    grey, order = (125, 135, 165), sorted(scene.points)
    start = View(chosen=focus)
    view = View(zoom=0.35, chosen=focus)            # opens by flying in
    aim = View(chosen=focus)                        # where the view is easing towards
    spinning, held, moved, pending = True, None, False, b""
    where: dict[str, tuple[float, float, float]] = {}
    shown: list[str] = []
    began = before = time.monotonic()
    out = console.file
    # Alternate screen, no cursor, mouse reports.
    out.write("\x1b[?1049h\x1b[?25l\x1b[?1002h\x1b[?1006h\x1b[2J")
    size = None
    try:
        while True:
            now = time.monotonic()
            lapse, before = min(0.2, now - before), now
            if spinning:
                aim.yaw += 0.45 * lapse
            ease = 1 - exp(-lapse * 9)
            view.yaw += (aim.yaw - view.yaw) * ease
            view.pitch += (aim.pitch - view.pitch) * ease
            view.zoom += (aim.zoom - view.zoom) * ease
            view.chosen, view.labels, view.clock = aim.chosen, aim.labels, now - began
            if console.size != size:
                size, shown = console.size, []
            width, height = size
            drawn, where = cells(scene, width, height, view, backdrop=True)
            _banner(drawn, 0, 1, width, [
                (title, PAPER, True),
                (f"   {len(scene.points)} nodes  {len(scene.links)} links", grey, False)])
            if view.chosen is not None and height > 6:
                name = view.chosen
                _banner(drawn, 2, 1, width, [(name, _CHOSEN, True)])
                for row, sign, others in ((3, charset().arrow, scene.leads[name]),
                                          (4, "<-" if charset().name == "ascii" else "←",
                                           scene.comes[name])):
                    more = f", +{len(others) - 6} more" if len(others) > 6 else ""
                    listed = ", ".join(short_name(o) for o in others[:6]) or "nothing"
                    _banner(drawn, row, 1, width, [(f"{sign} ", _CHOSEN, False),
                                                   (listed + more, PAPER, False)])
            tips = [("drag", "turn"), ("wheel", "zoom"), ("click", "choose"), ("tab", "next"),
                    ("space", "stop" if spinning else "spin"), ("l", "labels"), ("r", "reset"),
                    ("q", "quit")]
            _banner(drawn, height - 1, 1, width,
                    [part for key, does in tips
                     for part in ((key, SERIES[0], True), (f" {does}   ", grey, False))])
            rows = painted(drawn, width, height)
            changed = [f"\x1b[{i + 1}H{row}" for i, row in enumerate(rows)
                       if i >= len(shown) or shown[i] != row]
            shown = rows
            # Shown all at once by terminals that can, so nothing tears.
            out.write("\x1b[?2026h" + "".join(changed) + "\x1b[?2026l")
            out.flush()

            found, pending = events(pending + read(max(0.0, _FRAME - time.monotonic() + now)))
            for event in found:
                if isinstance(event, tuple):
                    what, x, y = event
                    if what in ("in", "out"):
                        aim.zoom *= 1.12 if what == "in" else 1 / 1.12
                    elif what == "press":
                        held, moved = (x, y), False
                    elif what == "drag" and held:
                        aim.yaw += (x - held[0]) * 0.035
                        aim.pitch += (y - held[1]) * 0.07
                        held, moved, spinning = (x, y), True, False
                    elif what == "release" and held:
                        if not moved:
                            aim.chosen = _under(where, x, y)
                        held = None
                elif event in ("q", "Q"):
                    return
                elif event == " ":
                    spinning = not spinning
                elif event in ("left", "right"):
                    aim.yaw += 0.2 if event == "right" else -0.2
                    spinning = False
                elif event in ("up", "down"):
                    aim.pitch += 0.2 if event == "down" else -0.2
                elif event in ("+", "="):
                    aim.zoom *= 1.2
                elif event in ("-", "_"):
                    aim.zoom /= 1.2
                elif event in ("\t", "back"):
                    step = 1 if event == "\t" else -1
                    at = order.index(aim.chosen) + step if aim.chosen else min(0, step)
                    aim.chosen = order[at % len(order)]
                elif event in ("l", "L"):
                    aim.labels = not aim.labels
                elif event in ("r", "R"):
                    view.yaw %= 2 * pi              # take the short way back
                    aim.yaw, aim.pitch, aim.zoom = start.yaw, start.pitch, start.zoom
                    aim.chosen, spinning = focus, True
            aim.zoom = max(0.3, min(6.0, aim.zoom))
            aim.pitch = max(-pi / 2, min(pi / 2, aim.pitch))
    finally:
        out.write("\x1b[?1006l\x1b[?1002l\x1b[0m\x1b[?25h\x1b[?1049l")
        out.flush()


def _under(where: dict[str, tuple[float, float, float]], x: int, y: int) -> str | None:
    """The node at or right beside a clicked character."""
    near = {n: sqrt((c - x) ** 2 + (2 * (r - y)) ** 2) - size for n, (c, r, size) in where.items()}
    best = min(near, key=near.get)
    return best if near[best] <= 1.5 else None


def render_graph3d(graph: Graph, title: str) -> None:
    if emit_graph(graph):
        return
    links = [(a, b) for a, b, _ in graph.links]
    scene = Scene(place(graph.nodes, links), links)
    # The file itself, not console.is_terminal: FORCE_COLOR makes that true in a pipe.
    if console.file.isatty() and not console.is_dumb_terminal:
        with _keyboard() as read:
            if read:
                with suppress(KeyboardInterrupt):       # Ctrl-C also closes the view
                    _explore(scene, title, graph.focus, read)
                return

    section(escape(title))
    for line in frame(scene, min(120, (console.width or 80) - 2), 32, View(chosen=graph.focus)):
        console.print(Text("  ") + line)
    console.print("\n  [dim]Links brighten towards their target; colours are groups of "
                  "closely linked nodes.[/dim]\n")
    graph_summary(graph)

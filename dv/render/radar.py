"""Several measures of a few items, each item a closed shape around a centre."""

from math import cos, pi, sin
from string import ascii_lowercase

from rich.markup import escape
from rich.text import Text

from dv.core.errors import DvError
from dv.render.colour import RGB, hue, mix, style
from dv.render.common import fmt_num, section, simple_table
from dv.render.graph import short_name
from dv.render.graph3d import _DOTS
from dv.render.json_out import emit, json_mode
from dv.render.theme import charset, console

_COLOURS = ["cyan", "magenta", "yellow", "green", "red", "blue"]
Shape = tuple[str, list[float | None]]


def corner(axis: int, axes: int, share: float, width: int, height: int) -> tuple[float, float]:
    """Where `share` of the way along an axis falls, in dots (2 x 4 per character)."""
    angle = 2 * pi * axis / axes
    radius = (height - 3) * 2 * share           # leaves a row above and below for labels
    return width + radius * sin(angle), height * 2 - radius * cos(angle)


def _inside(shape: list[tuple[float, float]], x: float, y: float) -> bool:
    """Whether a point is within a closed shape: a line from it crosses an odd number of sides."""
    odd = False
    for (x0, y0), (x1, y1) in zip(shape, [*shape[1:], shape[0]], strict=True):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) / (y1 - y0) * (x1 - x0):
            odd = not odd
    return odd


def draw(shapes: list[Shape], ends: list[float], labels: list[str], width: int,
         height: int) -> list[Text]:
    """The web, its axis labels, and every shape, its corners marked by its letter."""
    fine = charset().name != "ascii"
    n = len(ends)
    dots: dict[tuple[int, int], int] = {}
    cells: dict[tuple[int, int], tuple[str, str]] = {}

    fill: dict[tuple[int, int], RGB] = {}

    def line(start: tuple[float, float], end: tuple[float, float], ch: str, how: str) -> None:
        steps = max(1, int(max(abs(end[0] - start[0]), abs(end[1] - start[1]))))
        for i in range(steps + 1):
            x, y = (int(a + (b - a) * i / steps) for a, b in zip(start, end, strict=True))
            cell = y // 4, x // 2
            dots[cell] = dots.get(cell, 0) | _DOTS[y % 4][x % 2]
            cells[cell] = (chr(0x2800 + dots[cell]) if fine else ch), how

    def spot(axis: int, share: float) -> tuple[float, float]:
        return corner(axis % n, n, share, width, height)

    for i in range(n):
        line(spot(i, 0), spot(i, 1), ".", "dim")
        for ring in (0.5, 1):
            line(spot(i, ring), spot(i + 1, ring), ".", "dim")
    marks = []
    for k, (_, values) in enumerate(shapes):
        letter, colour = ascii_lowercase[k], _COLOURS[k % len(_COLOURS)]
        at = [spot(i, (v or 0) / end) for i, (v, end) in enumerate(zip(values, ends, strict=True))]
        for i in range(n):
            line(at[i], at[(i + 1) % n], letter, colour)
        marks += [((int(y // 4), int(x // 2)), letter.upper(), f"bold {colour}") for x, y in at]
        if fine:
            for r in range(height):             # tint what the shape covers
                for c in range(width):
                    if _inside(at, c * 2 + 1, r * 4 + 2):
                        fill[r, c] = mix(fill.get((r, c), hue.night), hue.named[colour], 0.28)
    for cell, letter, how in marks:
        cells[cell] = letter, how

    for i, text in enumerate(labels):
        x, y = spot(i, 1)
        row, col = int(y // 4), int(x // 2)
        lean = sin(2 * pi * i / n)
        if abs(lean) < 0.1:                     # straight up or down
            row += -1 if i == 0 else 1
            col -= len(text) // 2
        else:
            text = f" {text}" if lean > 0 else f"{text} "       # clear of the web
            col += 1 if lean > 0 else -len(text)
        for k, ch in enumerate(text):
            cells[row, col + k] = ch, "bold"

    lines = []
    for r in range(height):
        out = Text("  ")
        for c in range(width):
            ch, how = cells.get((r, c), (" ", ""))
            if (r, c) in fill:
                fore = hue.named.get(how.removeprefix("bold "),
                                     hue.paper if how == "bold" else (120,) * 3)
                out.append(ch, style(fore, fill[r, c], "bold" in how))
            else:
                out.append(ch, how)
        if not fill:
            out.rstrip()
        lines.append(out)
    while not lines[-1].plain.strip():            # an odd number of axes ends above the last row
        lines.pop()
    return lines


def render_radar(shapes: list[Shape], axes: list[str], total: int, top: float | None,
                 height: int, title: str) -> None:
    if json_mode():
        emit("shapes", [{"name": n, **dict(zip(axes, v, strict=True))} for n, v in shapes])
        return
    if not shapes:
        console.print("[dim]No data[/dim]")
        return
    known = [[v[i] for _, v in shapes if v[i] is not None] for i in range(len(axes))]
    for axis, values in zip(axes, known, strict=True):
        if min(values, default=0) < 0:
            raise DvError(f"Column {axis!r} has negative values, which a radar cannot place",
                          hint="Compare it with bar --avg instead.")
    ends = [max(top or 0, *v, 0) or 1 for v in known]
    labels = [f"{short_name(a)} {fmt_num(e)}" for a, e in zip(axes, ends, strict=True)]
    width = (console.width or 80) - 2
    longest = max(map(len, labels))
    height = min(height, (width - 2 * longest - 4) // 2 + 3)
    section(escape(title))
    if height < 9:
        console.print("  [dim]The terminal is too narrow to draw this.[/dim]\n")
    else:
        for text in draw(shapes, ends, labels, width, height):
            console.print(text, no_wrap=True)
        console.print()
    table = simple_table("", "name", *((a, {"justify": "right"}) for a in axes))
    for k, (name, values) in enumerate(shapes):
        table.add_row(Text(ascii_lowercase[k].upper(), style=f"bold {_COLOURS[k % len(_COLOURS)]}"),
                      Text(name), *(fmt_num(v) for v in values))
    console.print(table)
    console.print("\n  [dim]The centre is 0; each axis ends at the number beside its name.[/dim]")
    if len(shapes) < total:
        console.print(f"  [dim]First {len(shapes)} of {total:,}; raise --limit, or pick some "
                      "with --where before the file.[/dim]")
    console.print()

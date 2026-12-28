"""Parts of a whole as tiles, each with the share of the area it has of the total."""

from collections import defaultdict

from rich.markup import escape
from rich.text import Text

from dv.render.colour import NAMED, NIGHT, PAPER, RGB, mix, style
from dv.render.common import fmt_num, kv_pairs, section
from dv.render.graph import _GLYPHS, short_name
from dv.render.json_out import emit, json_mode
from dv.render.theme import charset, console

_COLOURS = ["cyan", "magenta", "green", "yellow", "blue", "red"]
_HEAVY = {3: "━", 12: "┃", 10: "┏", 9: "┓", 6: "┗", 5: "┛",
          14: "┣", 13: "┫", 11: "┳", 7: "┻", 15: "╋"}
_LEFT, _RIGHT, _UP, _DOWN = 1, 2, 4, 8

Rect = tuple[int, int, int, int]        # top, left, bottom, right: the lines around a tile


def tile(values: list[float], area: Rect) -> list[Rect]:
    """Cut `area` in proportion to `values` (largest first), keeping tiles near square.

    The squarified treemap: fill strips along the shorter side, starting a new
    strip once another tile would make the worst shape in this one worse.
    Neighbours share a line, so together they cover the area exactly.
    """
    top, left, bottom, right = area
    y, x = float(top), left / 2                 # a character is about twice as tall as wide
    h, w = float(bottom - top), (right - left) / 2
    scale = h * w / sum(values)
    sizes = [v * scale for v in values]
    out: list[Rect] = []
    while sizes:
        side = min(h, w)

        def worst(strip: list[float], side: float = side) -> float:
            thick = sum(strip) / side
            return max(max(thick * thick / s, s / (thick * thick)) for s in strip)

        n = 1
        while n < len(sizes) and worst(sizes[:n + 1]) <= worst(sizes[:n]):
            n += 1
        strip, sizes = sizes[:n], sizes[n:]
        thick = sum(strip) / side
        at = 0.0
        for s in strip:
            end = at + s / thick
            y0, y1, x0, x1 = ((y + at, y + end, x, x + thick) if w >= h
                              else (y, y + thick, x + at, x + end))
            out.append((round(y0), round(x0 * 2), round(y1), round(x1 * 2)))
            at = end
        if w >= h:
            x, w = x + thick, max(w - thick, 1e-9)
        else:
            y, h = y + thick, max(h - thick, 1e-9)
    return out


def _outline(rect: Rect, lines: dict[tuple[int, int], int]) -> None:
    top, left, bottom, right = rect
    for r in (top, bottom):
        for c in range(left, right + 1):
            lines[r, c] |= (_LEFT if c > left else 0) | (_RIGHT if c < right else 0)
    for c in (left, right):
        for r in range(top, bottom + 1):
            lines[r, c] |= (_UP if r > top else 0) | (_DOWN if r < bottom else 0)


def draw(groups: list[tuple[str, float, list[tuple[str, float]]]], width: int,
         height: int) -> tuple[list[Text], list[tuple[str, float]]]:
    """The tiles as text, and those too small to carry their name.

    Each group is (name, amount, parts); with parts it is a frame around them.
    """
    total = sum(v for _, v, _ in groups)
    nested = any(kids for _, _, kids in groups)
    inner: dict[tuple[int, int], int] = defaultdict(int)
    outer: dict[tuple[int, int], int] = defaultdict(int)
    words: dict[tuple[int, int], tuple[str, str]] = {}
    unnamed = []

    def write(r: int, c: int, text: str, style: str) -> None:
        for i, ch in enumerate(text):
            words[r, c + i] = ch, style

    def label(name: str, value: float, rect: Rect, colour: str) -> bool:
        top, left, bottom, right = rect
        rows, room = bottom - top - 1, right - left - 3
        text = short_name(name)
        if rows < 1 or room < min(len(text), 6):
            return False
        amount, share = fmt_num(value), f"{value / total * 100:.1f}%"
        lines = [text if len(text) <= room else short_name(name, room)]
        if rows == 1:
            if len(f"{lines[0]} {amount}") <= room:
                lines[0] += f" {amount}"
        else:
            both = f"{amount}  {share}"
            lines += [both] if len(both) <= room else [
                s for s in (amount, share) if len(s) <= room]
        start = top + 1 + max(0, rows - len(lines)) // 2
        for i, line in enumerate(lines[:rows]):
            write(start + i, left + 2, line, f"bold {colour}" if i == 0 else colour)
        return True

    boxes = tile([v for _, v, _ in groups], (0, 0, height - 1, width - 1))
    for i, ((name, value, kids), box) in enumerate(zip(groups, boxes, strict=True)):
        colour = _COLOURS[i % len(_COLOURS)]
        top, left, bottom, right = box
        if bottom == top or right == left:      # rounded away
            unnamed.append((name, value))
            continue
        _outline(box, outer if nested else inner)
        if not kids:
            if not label(name, value, box, colour):
                unnamed.append((name, value))
            continue
        heading = f" {short_name(name)} {fmt_num(value)} "
        room = right - left - 1
        if len(heading) > room and room >= 8:
            heading = f" {short_name(short_name(name), room - 2)} "
        if len(heading) <= room:
            write(top, left + 1, heading, f"bold {colour}")
        else:
            unnamed.append((name, value))
        for (kid, amount), rect in zip(kids, tile([v for _, v in kids], box), strict=True):
            if rect[0] == rect[2] or rect[1] == rect[3]:
                unnamed.append((f"{name} / {kid}", amount))
                continue
            _outline(rect, inner)
            if not label(kid, amount, rect, colour):
                unnamed.append((f"{name} / {kid}", amount))

    plain = charset().name == "ascii"
    # Deep enough that the white names on them stay readable.
    fill: dict[tuple[int, int], RGB] = {}
    for i, ((_, _, kids), box) in enumerate(zip(groups, boxes, strict=True)):
        colour = NAMED[_COLOURS[i % len(_COLOURS)]]
        rects = tile([v for _, v in kids], box) if kids else [box]
        for k, (top, left, bottom, right) in enumerate(rects):
            shade = mix(NIGHT, colour, 0.55 - 0.3 * k / max(1, len(rects)))
            for r in range(top, bottom + 1):
                for c in range(left, right + 1):
                    fill[r, c] = shade
    lines = []
    for r in range(height):
        line = Text("  ")
        for c in range(width):
            mask, frame = inner[r, c] | outer[r, c], bool(outer[r, c])
            back = fill.get((r, c)) if not plain else None
            if (r, c) in words:
                ch, how = words[r, c]
                line.append(ch, style(PAPER, back, "bold" in how) if back else how)
            elif not mask:
                line.append(" ", style(None, back))
            elif plain:
                line.append({3: "=" if frame else "-", 12: "|" if frame or not nested else ":"}
                            .get(mask, "+"), "default" if frame else "dim")
            else:
                line.append((_HEAVY if frame else _GLYPHS)[mask],
                            style(NIGHT if back else None, back))
        lines.append(line)
    return lines, unnamed


def render_treemap(rows: list[tuple], levels: list[str], skipped: int, height: int,
                   title: str) -> None:
    if json_mode():
        emit("parts", [dict(zip([*levels, "value"], r, strict=True)) for r in rows])
        return
    if not rows:
        console.print("[dim]Nothing with an amount above zero[/dim]")
        return
    section(escape(title))
    kids: dict[str, list[tuple[str, float]]] = defaultdict(list)
    amounts: dict[str, float] = defaultdict(float)
    for name, *rest, value in rows:
        amounts[name] += value
        if rest:
            kids[name].append((rest[0], value))
    groups = [(n, v, kids[n]) for n, v in sorted(amounts.items(), key=lambda kv: -kv[1])]
    lines, unnamed = draw(groups, (console.width or 80) - 3, height)
    for line in lines:
        console.print(line, no_wrap=True)
    console.print()
    kv_pairs([("total", fmt_num(sum(amounts.values())))])
    if unnamed:
        shown = ", ".join(f"{n} {fmt_num(v)}" for n, v in unnamed[:10])
        more = f", +{len(unnamed) - 10:,} more" if len(unnamed) > 10 else ""
        console.print(Text(f"  Too small to label: {shown}{more}", style="dim"))
    if skipped:
        console.print(f"  [dim]{skipped:,} rows with a negative or blank amount "
                      "are left out.[/dim]")
    console.print()

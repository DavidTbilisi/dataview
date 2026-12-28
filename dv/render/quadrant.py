"""Items placed by two measures, in the four zones made by splitting each."""

from rich.markup import escape
from rich.text import Text

from dv.render.colour import NAMED, NIGHT, mix, style
from dv.render.common import fmt_num, section
from dv.render.graph import short_name
from dv.render.json_out import emit, json_mode
from dv.render.theme import charset, console

Item = tuple[str, float, float]
_COLOURS = ["green", "cyan", "yellow", "red"]       # top left, top right, bottom left, bottom right
_LISTED = 8


def zone(item: Item, split: tuple[float, float]) -> int:
    """0 top left, 1 top right, 2 bottom left, 3 bottom right. On the line counts as high."""
    return (0 if item[2] >= split[1] else 2) + (item[1] >= split[0])


def place(value: float, low: float, high: float, size: int) -> int:
    return round((value - low) / (high - low) * (size - 1)) if high > low else size // 2


def draw(items: list[Item], split: tuple[float, float], zones: list[str], width: int,
         height: int) -> list[Text]:
    """The plot in its frame; a name is left out where it would cover something."""
    plain = charset().name == "ascii"
    h, v = charset().h, charset().v
    xs, ys = [i[1] for i in items] + [split[0]], [i[2] for i in items] + [split[1]]
    ends = min(xs), max(xs), min(ys), max(ys)
    # Points keep clear of the frame.
    col = lambda x: 2 + place(x, ends[0], ends[1], width - 4)           # noqa: E731
    row = lambda y: height - 2 - place(y, ends[2], ends[3], height - 2)     # noqa: E731
    middle, level = col(split[0]), row(split[1])

    def spot(item: Item) -> tuple[int, int]:
        """An item's cell. The line itself is the high side, so a low one steps off it."""
        r, c = row(item[2]), col(item[1])
        return (min(r + (r == level and item[2] < split[1]), height - 2),
                c - (c == middle and item[1] < split[0]))

    cells: dict[tuple[int, int], tuple[str, str]] = {}
    for c in range(width):
        cells |= {(0, c): (h, "dim"), (height - 1, c): (h, "dim"), (level, c): (h, "dim")}
    for r in range(height):
        for c in (0, middle, width - 1):
            crossing = r in (0, level, height - 1)
            cells[r, c] = ("+" if plain else "┼") if crossing else v, "dim"
    if not plain:
        cells |= {pos: (ch, "dim") for pos, ch in {
            (0, 0): "┌", (0, width - 1): "┐", (height - 1, 0): "└", (height - 1, width - 1): "┘",
            (0, middle): "┬", (height - 1, middle): "┴", (level, 0): "├",
            (level, width - 1): "┤"}.items()}

    taken = {spot(i) for i in items}
    for item in items:
        cells[spot(item)] = "o" if plain else "●", f"bold {_COLOURS[zone(item, split)]}"

    def write(r: int, start: int, text: str, style: str) -> bool:
        """Write on free cells only, with a space kept on each side."""
        room = {(r, c) for c in range(start - 1, start + len(text) + 1)}
        if start < 1 or start + len(text) >= width or any(
                p in taken or cells.get(p, ("", ""))[0] in (v, "+", "┼")
                for p in room):
            return False
        cells.update({(r, start + k): (ch, style) for k, ch in enumerate(f" {text} ", -1)})
        taken.update(room)
        return True

    for item in items:
        name, (r, c) = short_name(item[0]), spot(item)
        taken.discard((r, c))           # its own mark is no obstacle
        write(r, c + 2, name, "default") or write(r, c - 1 - len(name), name, "default")
        taken.add((r, c))
    for k, name in enumerate(zones):
        left, right = (1, middle) if k % 2 == 0 else (middle + 1, width - 1)
        text = short_name(name, max(4, right - left - 2))
        start = left + (right - left - len(text)) // 2
        near = (1, 2) if k < 2 else (height - 2, height - 3)
        for r in near:
            inside = r < level if k < 2 else r > level
            if inside and write(r, start, text, f"italic {_COLOURS[k]}"):
                break

    y_marks = {0: ends[3], level: split[1], height - 1: ends[2]}
    pad = max(len(fmt_num(y)) for y in y_marks.values())
    lines = []
    for r in range(height):
        line = Text("  ")
        line.append((fmt_num(y_marks[r]) if r in y_marks else "").rjust(pad) + " ", "dim")
        for c in range(width):
            ch, how = cells.get((r, c), (" ", ""))
            line.append(ch, how)
            if not plain:
                back = NAMED[_COLOURS[(0 if r <= level else 2) + (c >= middle)]]
                line.stylize(style(None, mix(NIGHT, back, 0.16)), len(line) - 1)
        lines.append(line)
    under = [" "] * width
    for value, at in ((ends[0], 0), (ends[1], width), (split[0], middle)):
        text = fmt_num(value)
        start = min(max(0, at - len(text) // 2), width - len(text))
        if all(ch == " " for ch in under[max(0, start - 1):start + len(text) + 1]):
            under[start:start + len(text)] = text
    lines.append(Text(" " * (pad + 3) + "".join(under).rstrip(), style="dim"))
    return lines


def render_quadrant(items: list[Item], split: tuple[float, float], x: str, y: str,
                    zones: list[str] | None, total: int, height: int) -> None:
    zones = zones or [f"low {x}, high {y}", f"high {x}, high {y}",
                      f"low {x}, low {y}", f"high {x}, low {y}"]
    if json_mode():
        emit("quadrant", {"split": {x: split[0], y: split[1]}, "items": [
            {"name": i[0], x: i[1], y: i[2], "zone": zones[zone(i, split)]} for i in items]})
        return
    if not items:
        console.print("[dim]No data[/dim]")
        return
    section(escape(f"{y} against {x}"))
    pad = max(len(fmt_num(v)) for v in (split[1], *(i[2] for i in items)))
    for line in draw(items, split, zones, max(20, (console.width or 80) - pad - 4), height):
        console.print(line, no_wrap=True, overflow="crop")
    console.print()
    for k, name in enumerate(zones):
        names = [i[0] for i in items if zone(i, split) == k]
        more = f", +{len(names) - _LISTED:,} more" if len(names) > _LISTED else ""
        console.print(Text.assemble("  ", (f"{name} ({len(names)})", f"bold {_COLOURS[k]}"),
                                    "  ", ", ".join(names[:_LISTED]) + more))
    console.print(f"\n  [dim]Split at {escape(x)} {fmt_num(split[0])} and "
                  f"{escape(y)} {fmt_num(split[1])}.[/dim]")
    if len(items) < total:
        console.print(f"  [dim]First {len(items):,} of {total:,} rows; "
                      "raise --limit for more.[/dim]")
    console.print()

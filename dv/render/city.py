"""A grid of two columns as a wireframe city: the taller the building, the larger the amount."""

from rich.cells import cell_len, set_cell_size
from rich.markup import escape
from rich.text import Text

from dv.render.colour import RGB, gradient, hue, mix, style
from dv.render.common import fmt_num, kv_pairs, section
from dv.render.graph3d import _DOTS
from dv.render.json_out import emit, json_mode
from dv.render.theme import charset, console

_NAME = 16          # longest name beside the city
_WALL = 0.14        # street on each side of a building, as a share of its lot
_LOT = 4            # least depth of a lot in dots: one line of text, so every name fits
Spot = tuple[float, float]


class _Canvas:
    """Dots in braille characters. Whatever is drawn later is nearer."""

    def __init__(self, width: int, height: int):
        self.width, self.height = width * 2, height * 4
        self.dots: dict[tuple[int, int], int] = {}
        self.colour: dict[tuple[int, int], RGB] = {}
        self.walls: dict[tuple[int, int], list[RGB]] = {}      # behind the dots of a cell
        self.words: dict[tuple[int, int], tuple[str, RGB]] = {}

    def dot(self, x: int, y: int, colour: RGB) -> None:
        if 0 <= x < self.width and 0 <= y < self.height:
            cell = y // 4, x // 2
            self.dots[cell] = self.dots.get(cell, 0) | _DOTS[y % 4][x % 2]
            self.colour[cell] = colour

    def line(self, a: Spot, b: Spot, colour: RGB, thick: bool = False) -> None:
        steps = max(1, round(max(abs(b[0] - a[0]), abs(b[1] - a[1]))))
        upright = a[0] == b[0]
        for i in range(steps + 1):
            x, y = round(a[0] + (b[0] - a[0]) * i / steps), round(a[1] + (b[1] - a[1]) * i / steps)
            self.dot(x, y, colour)
            if thick:           # the second dot stays in the same character
                self.dot(x ^ 1 if upright else x, y if upright else y ^ 1, colour)

    def fill(self, x: int, top: float, bottom: float, colour: RGB) -> None:
        """A solid strip, hiding whatever was drawn there."""
        for y in range(max(0, round(top)), min(self.height - 1, round(bottom)) + 1):
            if not 0 <= x < self.width:
                continue
            cell = y // 4, x // 2
            self.walls.setdefault(cell, [hue.night] * 8)[y % 4 * 2 + x % 2] = colour
            if cell in self.dots:
                self.dots[cell] &= ~_DOTS[y % 4][x % 2]

    def write(self, text: str, x: int, row: int, colour: RGB) -> None:
        for ch in text:
            self.words[row, x] = ch, colour
            if cell_len(ch) == 2:
                self.words[row, x + 1] = "", colour
            x += cell_len(ch)

    def lines(self) -> list[Text]:
        plain = charset().name == "ascii"
        ends: dict[int, int] = {}           # the last character of each line
        for r, c in (*self.dots, *self.words, *self.walls):
            ends[r] = max(c, ends.get(r, -1))
        out = []
        for r in range(self.height // 4):
            line = Text(no_wrap=True, overflow="crop")
            for c in range(ends.get(r, -1) + 1):
                mask = self.dots.get((r, c), 0)
                back = None
                if (r, c) in self.walls:        # what covers most of the character
                    wall = self.walls[r, c]
                    back = max(wall, key=wall.count)
                    back = None if back == hue.night else back
                if (r, c) in self.words:
                    ch, colour = self.words[r, c]
                    line.append(ch, style(colour))
                elif mask:
                    # shortcut: ASCII shows only how full a character is, so edges are rough;
                    # draw them with / \ | if --ascii matters here.
                    ch = ".:*#"[(mask.bit_count() - 1) // 2] if plain else chr(0x2800 + mask)
                    line.append(ch, style(self.colour[r, c], back))
                else:
                    line.append(" ", style(None, back))
            out.append(line)
        return out


def _short(name: str) -> str:
    name = "".join(ch if ch.isprintable() else " " for ch in name)
    if cell_len(name) <= _NAME:
        return name
    return set_cell_size(name, _NAME - 1).rstrip() + ("~" if charset().name == "ascii" else "…")


def room_for(rows: list[str], cols: list[str], width: int, height: int) -> int:
    """How many rows and columns together fit, each needing a lot of its own."""
    names = sum(max(cell_len(_short(n)) for n in side) + 2 for side in (rows, cols))
    # The ground takes at most two thirds of the height; the rest is for the buildings.
    return max(2, min((width - names) // _LOT, height * 2 // 3 * 4 // _LOT))


def draw(rows: list[str], cols: list[str], amounts: dict[tuple[str, str], float],
         width: int, height: int) -> list[Text]:
    """Rows run back to front down the right side, columns along the left."""
    canvas = _Canvas(width, height)
    n, m = len(cols), len(rows)
    left = max(cell_len(_short(c)) for c in cols) + 2
    right = max(cell_len(_short(r)) for r in rows) + 2
    # Twice as wide as deep, and square lots, whichever of the two directions is short of room.
    deep = max(1.0, min((width - left - right) * 2 / (n + m) / 2, height * 4 * 0.6 / (n + m), 14))
    wide = deep * 2
    start_x = left * 2 + m * wide + max(0, (width - left - right) * 2 - (n + m) * wide) / 2
    start_y = height * 4 - 1 - (n + m) * deep
    tallest = max(amounts.values(), default=0) or 1

    def at(u: float, v: float, up: float = 0) -> Spot:
        return start_x + (u - v) * wide, start_y + (u + v) * deep - up

    ground = mix(hue.night, hue.line, 0.6)
    for u in range(n + 1):
        canvas.line(at(u, 0), at(u, m), ground)
    for v in range(m + 1):
        canvas.line(at(0, v), at(n, v), ground)

    # Up to just below the top, from the back corner of the lot furthest back.
    ceiling = start_y + 2 * _WALL * deep - 1
    lots = sorted(((u, v) for u in range(n) for v in range(m)), key=lambda p: (p[0] + p[1], p[0]))
    for u, v in lots:
        amount = amounts.get((rows[v], cols[u]), 0)
        if amount <= 0:
            continue
        share = amount / tallest
        up = max(2.0, share * ceiling)
        top = amount == tallest
        colour = hue.glow if top else gradient(hue.heat, 0.35 + 0.6 * share)
        near, far = _WALL, 1 - _WALL
        back, west, east, front = ((u + near, v + near), (u + near, v + far),
                                   (u + far, v + near), (u + far, v + far))
        (x0, y0), (x1, y1), (x2, y2) = at(*west), at(*front), at(*east)
        roof = at(*back, up)[1]
        for x in range(round(x0), round(x2) + 1):       # solid: hides what is behind it
            f = min(1.0, max(0.0, (x - x0) / max(1, x1 - x0) if x <= x1 else
                             (x2 - x) / max(1, x2 - x1)))
            side = y0 if x <= x1 else y2
            eaves, foot = side - up + (y1 - side) * f, side + (y1 - side) * f
            canvas.fill(x, side - up + (roof - side + up) * f, eaves, mix(hue.night, colour, 0.15))
            canvas.fill(x, eaves, foot, mix(hue.night, colour, 0.08 if x <= x1 else 0.03))
        for a, b in ((west, front), (front, east)):
            canvas.line(at(*a), at(*b), colour, True)
        for a, b in ((west, back), (back, east), (east, front), (front, west)):
            canvas.line(at(*a, up), at(*b, up), colour, True)
        for corner in (west, front, east):
            canvas.line(at(*corner), at(*corner, up), colour, True)
        if top:                                         # lit windows
            for x in range(round(x1) + 3, round(x2) - 1, 3):
                y = y1 + (y2 - y1) * (x - x1) / max(1, x2 - x1)
                canvas.line((x, y), (x, y - up), colour)

    for u, name in enumerate(map(_short, cols)):
        x, y = at(u + 0.5, m)
        canvas.write(name, max(0, int(x // 2) - cell_len(name) - 1),
                     min(height - 1, int(y // 4)), hue.paper)
    for v, name in enumerate(map(_short, rows)):
        x, y = at(n, v + 0.5)
        canvas.write(name, int(x // 2) + 2, min(height - 1, int(y // 4)), hue.paper)
    return canvas.lines()


def render_city(cells: list[tuple[str, str, float]], rows: list[str], cols: list[str],
                height: int, title: str) -> None:
    """`rows` and `cols` are in the order to stand in; those that do not fit are left out."""
    if json_mode():
        emit("cells", [{"row": r, "column": c, "value": v} for r, c, v in cells])
        return
    amounts = {(r, c): v for r, c, v in cells}
    if not any(v > 0 for v in amounts.values()):
        console.print("[dim]Nothing with an amount above zero[/dim]")
        return
    section(escape(title))
    width = (console.width or 80) - 1
    left_out = []
    while len(rows) + len(cols) > room_for(rows, cols, width, height) and max(
            len(rows), len(cols)) > 1:
        longer = rows if len(rows) >= len(cols) else cols
        at = longer is cols
        smallest = min(reversed(longer), key=lambda k, at=at: sum(
            v for key, v in amounts.items() if key[at] == k))
        left_out.append(smallest)
        kept = [k for k in longer if k != smallest]
        rows, cols = (rows, kept) if at else (kept, cols)
    shown = {k: v for k, v in amounts.items() if k[0] in rows and k[1] in cols}
    for line in draw(rows, cols, shown, width, height):
        console.print(line, no_wrap=True)
    console.print()
    (row, col), most = max(shown.items(), key=lambda kv: kv[1])
    dash = charset().bullet
    kv_pairs([("tallest", f"{escape(row)} {dash} {escape(col)}  {fmt_num(most)}"),
              ("total", fmt_num(sum(amounts.values())))])
    notes = []
    if left_out:
        names = ", ".join(map(_short, left_out[:6]))
        more = f", +{len(left_out) - 6:,} more" if len(left_out) > 6 else ""
        notes.append(f"No room for the smallest: {names}{more}")
    if below := sum(v < 0 for v in shown.values()):
        notes.append(f"Below zero, so shown as an empty lot: {below:,}")
    for note in notes:
        console.print(Text(f"  {note}", style="dim"))
    console.print()

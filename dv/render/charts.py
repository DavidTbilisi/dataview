from math import atan2, log1p, pi, sqrt

from rich.text import Text

from dv.core.stats import ScatterGrid
from dv.render.colour import RGB, gradient, hue, mix, shaded, style
from dv.render.common import section
from dv.render.graph3d import _DOTS
from dv.render.json_out import emit, json_mode
from dv.render.theme import charset, console, rich_colour


def _bar_text(value: float, max_value: float, width: int) -> Text:
    """A proportional bar in the active charset, with a fractional tail if it has one."""
    if max_value == 0:
        return Text(" " * width)
    return shaded(charset().bar_of(value, max_value, width), hue.cool, width)


def render_bar(
    rows: list[tuple[str, int | float]],
    title: str = "",
    width: int | None = None,
    sort: bool = False,
) -> None:
    if json_mode():
        emit("bars", [{"label": str(k), "value": v} for k, v in rows])
        return

    if not rows:
        console.print("[dim]No data[/dim]")
        return

    # A group whose every value is blank sums to nothing, which is drawn as no bar.
    rows = [(k, v or 0) for k, v in rows]
    if sort:
        rows = sorted(rows, key=lambda r: r[1], reverse=True)

    # A bar is as long as its value is large, whichever side of zero it is on: the
    # minus sign is in the number beside it.
    max_val = max(abs(v) for _, v in rows) or 1
    label_width = max(len(str(k)) for k, _ in rows)
    val_strs = [f"{v:,.2f}" if isinstance(v, float) else str(v) for _, v in rows]
    val_width = max(len(s) for s in val_strs)

    # leave room for: indent(2) + label + gap(2) + bar + gap(2) + value
    term_width = console.width or 80
    bar_width = width or max(10, term_width - label_width - val_width - 8)

    if title:
        section(title)

    for (label, value), val_str in zip(rows, val_strs, strict=True):
        line = Text("  ")
        line.append(str(label).ljust(label_width), style="default")
        line.append("  ")
        drawn = _bar_text(abs(float(value)), float(max_val), bar_width)
        line.append_text(drawn)
        line.append(" " * (bar_width - len(drawn) + 2))
        line.append(val_str.rjust(val_width), style="dim")
        console.print(line)

    console.print()


_SPARSE = 80        # up to this many points each gets a whole character


def render_scatter(
    grid_data: ScatterGrid | None,
    x_label: str = "x",
    y_label: str = "y",
    width: int | None = None,
    height: int = 20,
) -> None:
    """Draw pre-binned points. See `core.stats.scatter_grid` for the aggregation.

    Points arrive binned at a resolution finer than any terminal, so folding
    them onto the character grid here moves nothing by more than a cell.
    """
    if json_mode():
        emit("points", [] if grid_data is None else [
            {"x": x, "y": y, "count": n} for x, y, n in grid_data.points
        ])
        return

    if grid_data is None or not grid_data.points:
        console.print("[dim]No data[/dim]")
        return

    x_min, x_max = grid_data.x_min, grid_data.x_max
    y_min, y_max = grid_data.y_min, grid_data.y_max
    x_rng = x_max - x_min or 1.0
    y_rng = y_max - y_min or 1.0

    term_width = console.width or 80
    # y-axis label column uses up to 8 chars; leave 4 for right margin
    y_label_w = max(len(f"{y_max:.4g}"), len(f"{y_min:.4g}"), 3) + 1
    plot_w = width or max(20, term_width - y_label_w - 5)
    plot_h = height

    # Many points are placed to an eighth of a character, in braille dots.
    fine = charset().name != "ascii" and sum(n for *_, n in grid_data.points) > _SPARSE
    wide, tall = (2, 4) if fine else (1, 1)
    grid: list[list[int]] = [[0] * plot_w for _ in range(plot_h)]
    masks: dict[tuple[int, int], int] = {}
    for x, y, n in grid_data.points:
        col = int((x - x_min) / x_rng * (plot_w * wide - 1))
        row = int((y_max - y) / y_rng * (plot_h * tall - 1))
        cell = row // tall, col // wide
        grid[cell[0]][cell[1]] += n
        if fine:
            masks[cell] = masks.get(cell, 0) | _DOTS[row % 4][col % 2]
    most = log1p(max(map(max, grid)))

    # y-axis ticks: top, mid, bottom
    tick_rows = {0: y_max, plot_h // 2: (y_max + y_min) / 2, plot_h - 1: y_min}

    section(f"{x_label} vs {y_label}")
    console.print(Text("  " + y_label, style="dim"))
    console.print()

    for r in range(plot_h):
        line = Text()
        tick_val = tick_rows.get(r)
        if tick_val is not None:
            label = f"{tick_val:.4g}"
            line.append(label.rjust(y_label_w), style="dim")
            line.append(" " + charset().v, style="dim")
        else:
            line.append(" " * y_label_w + "  ", style="dim")

        for c in range(plot_w):
            n = grid[r][c]
            if n == 0:
                line.append(" ")
            else:
                crowd = (log1p(n) - log1p(1)) / ((most - log1p(1)) or 1)
                line.append(chr(0x2800 + masks[r, c]) if fine else charset().dot,
                            style(gradient([hue.series[0], *hue.heat[3:]], crowd), bold=n > 1))

        console.print(line)

    # x-axis line
    axis = Text()
    axis.append(" " * (y_label_w + 1), style="dim")
    axis.append(charset().corner + charset().h * plot_w, style="dim")
    console.print(axis)

    # x-axis tick labels: left, mid, right
    x_tick_line = Text()
    x_tick_line.append(" " * (y_label_w + 2))
    left_s = f"{x_min:.4g}"
    mid_s = f"{(x_min + x_max) / 2:.4g}"
    right_s = f"{x_max:.4g}"
    mid_pos = (plot_w - len(mid_s)) // 2
    right_pos = plot_w - len(right_s)
    row_chars = [" "] * plot_w
    for i, ch in enumerate(left_s):
        if i < plot_w:
            row_chars[i] = ch
    for i, ch in enumerate(mid_s):
        p = mid_pos + i
        if 0 <= p < plot_w:
            row_chars[p] = ch
    for i, ch in enumerate(right_s):
        p = right_pos + i
        if 0 <= p < plot_w:
            row_chars[p] = ch
    x_tick_line.append("".join(row_chars), style="dim")
    console.print(x_tick_line)

    # x-axis label centered below
    pad = y_label_w + 2 + (plot_w - len(x_label)) // 2
    console.print(Text(" " * pad + x_label, style="dim"))
    console.print()


def donut(shares: list[tuple[float, RGB]], height: int) -> list[Text]:
    """A ring divided by share, two pixels to a character, `height` * 2 + 1 wide."""
    radius, across = height - 0.5, height * 2 + 1
    ends, total = [], 0.0
    for share, _ in shares:
        total += share
        ends.append(total)

    def pixel(px: int, py: int) -> RGB | None:
        """The average of nine samples, which smooths the edges."""
        found = []
        for i in range(9):
            x, y = px - height + (i % 3 - 1) / 3, py + 0.5 - height + (i // 3 - 1) / 3
            away = sqrt(x * x + y * y)
            if radius * 0.55 <= away <= radius:
                turn = (0.25 - atan2(-y, x) / (2 * pi)) % 1
                which = next((k for k, end in enumerate(ends) if turn < end), len(ends) - 1)
                # Rounded like a tube: brightest along the middle of the ring.
                edge = abs(away / radius - 0.775) / 0.225
                found.append(mix(shares[which][1], (0, 0, 0), 0.35 * edge * edge))
        if len(found) < 5:
            return None
        return tuple(sum(c[k] for c in found) // len(found) for k in range(3))

    lines = []
    for row in range(height):
        line = Text()
        for x in range(across):
            top, bottom = pixel(x, row * 2), pixel(x, row * 2 + 1)
            line.append("▀" if top else "▄" if bottom else " ",
                        style(top or bottom, bottom if top else None))
        lines.append(line)
    return lines


def render_composition(
    rows: list[tuple[str, float]],
    title: str = "",
    width: int | None = None,
) -> None:
    if json_mode():
        total = sum(v for _, v in rows)
        emit("composition", [
            {"label": str(k), "value": v,
             "pct": (v / total * 100) if total else 0.0}
            for k, v in rows
        ])
        return

    if not rows:
        console.print("[dim]No data[/dim]")
        return

    total = sum(v for _, v in rows) or 1.0
    label_width = max(len(str(k)) for k, _ in rows)
    term_width  = console.width or 80
    ring: list[Text] = []
    colours = [hue.series[i % len(hue.series)] for i in range(len(rows))]
    if rich_colour() and term_width >= label_width + 60 and all(v >= 0 for _, v in rows):
        height = max(9, min(13, len(rows)))
        ring = donut([(v / total, c) for (_, v), c in zip(rows, colours, strict=True)], height)
    beside = len(ring[0]) + 3 if ring else 0
    bar_width   = width or max(10, term_width - label_width - 14 - beside)

    if title:
        section(title)

    above = max(0, len(ring) - len(rows)) // 2      # the rows sit level with the ring's middle
    for line in ring[:above]:
        console.print(Text("  ") + line)
    for i, ((label, value), colour) in enumerate(zip(rows, colours, strict=True), above):
        pct = value / total * 100
        pct_str = f"{pct:.1f}%"
        line = Text("  ")
        if ring:
            line.append_text(ring[i] if i < len(ring) else Text(" " * (beside - 3)))
            line.append("   ")
        line.append(str(label).ljust(label_width), style="default")
        line.append("  ")
        line.append(pct_str.rjust(6), style="dim")
        line.append("  ")
        line.append_text(shaded(charset().bar_of(pct, 100.0, bar_width),
                                [mix(colour, (0, 0, 0), 0.35), colour],
                                max(1, int(pct / 100 * bar_width))))
        console.print(line)
    for line in ring[above + len(rows):]:
        console.print(Text("  ") + line)

    console.print()
    total_str = f"{total:,.2f}" if isinstance(total, float) else str(int(total))
    console.print(Text(f"  Total: {total_str}", style="dim"))
    console.print()


def area(values: list[float], width: int, height: int) -> list[Text]:
    """A filled curve through the values, stretched to `width`, an eighth of a row fine."""
    low, high = min(values), max(values)
    glyphs = " " + charset().spark
    levels = []
    for c in range(width):
        at = c / max(1, width - 1) * (len(values) - 1)
        i = min(int(at), max(0, len(values) - 2))
        value = values[i] + (values[min(i + 1, len(values) - 1)] - values[i]) * (at - i)
        # The lowest still gets one eighth, so the curve has no holes.
        levels.append(1 + round((value - low) / ((high - low) or 1) * (height * 8 - 1)))
    lines = []
    for r in range(height):
        base = (height - 1 - r) * 8
        line = Text()
        for level in levels:
            part = max(0, min(8, level - base))
            line.append(glyphs[part], style(gradient(hue.cool, (base + part) / (height * 8))))
        lines.append(line)
    return lines


def render_sparkline(values: list[float], title: str = "") -> None:
    """Draw values in order. See `core.stats.spark_series` for the sampling."""
    if json_mode():
        emit("series", values)
        return

    if not values:
        console.print("[dim]No data[/dim]")
        return

    mn, mx = min(values), max(values)
    if title:
        section(title)
    if charset().name == "ascii":
        ramp = charset().spark
        console.print("  " + "".join(
            ramp[int((v - mn) / (mx - mn or 1) * (len(ramp) - 1))] for v in values),
            markup=False, highlight=False)
    else:
        ends = f"{mx:,.6g}", f"{mn:,.6g}"
        pad = max(map(len, ends))
        width = max(10, (console.width or 80) - pad - 5)
        height = 8
        for r, line in enumerate(area(values, width, height)):
            label = ends[0] if r == 0 else ends[1] if r == height - 1 else ""
            console.print(Text.assemble("  ", (label.rjust(pad) + " ", "dim"), line))
    console.print()

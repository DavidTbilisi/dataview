from rich.text import Text

from dv.render.common import heat, heat_legend, section
from dv.render.json_out import emit, json_mode
from dv.render.theme import console, rich_colour


def render_heatmap(
    cells: list[tuple[str, str, int]],
    title: str = "",
) -> None:
    """Draw pre-counted (row, column, count) cells. See `core.stats.cross_counts`."""
    if json_mode():
        emit("cells", [{"row": r, "column": c, "count": n} for r, c, n in cells])
        return

    if not cells:
        console.print("[dim]No data[/dim]")
        return

    row_keys = sorted({r for r, _, _ in cells})
    col_keys = sorted({c for _, c, _ in cells})
    counts = {(r, c): n for r, c, n in cells}

    max_count = max(counts.values()) if counts else 1
    col_width = max(len(k) for k in col_keys)
    if rich_colour():       # each tile holds its count
        col_width = max(col_width, len(f"{max_count:,}") + 2)
    row_label_width = max(len(k) for k in row_keys)

    if title:
        section(title)

    gap = " " if rich_colour() else "  "
    header = gap.join(k.center(col_width) if rich_colour() else k.ljust(col_width)
                      for k in col_keys)
    console.print(Text(" " * (row_label_width + 4) + header, style="dim"))

    for rk in row_keys:
        line = Text(f"  {rk.ljust(row_label_width)}  ")
        for ck in col_keys:
            count = counts.get((rk, ck), 0)
            line.append(gap if ck != col_keys[0] else "")
            line.append_text(heat(count / max_count if max_count else 0, col_width, f"{count:,}"))
        console.print(line)

    console.print()
    console.print(heat_legend())
    console.print()

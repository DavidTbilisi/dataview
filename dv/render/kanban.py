"""A board: one column per status, one card per row."""

from rich import box
from rich.console import Group
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from dv.render.colour import hue, on, style
from dv.render.common import section
from dv.render.gantt import STATUS_KIND
from dv.render.json_out import emit, json_mode
from dv.render.theme import charset, console, rich_colour

# The order work moves in. A status not listed keeps its place in the file,
# between what is active and what is done.
_ORDER = {"todo": 0, "active": 1, "blocked": 2, "done": 4}
_NARROWEST = 16


def board_order(statuses: list[str]) -> list[str]:
    return sorted(statuses, key=lambda s: _ORDER.get(STATUS_KIND.get(s.lower(), ""), 3))


_COLOUR = {"done": "green", "active": "cyan", "blocked": "red", "todo": "yellow"}


def render_kanban(columns: list[tuple[str, int, list[str]]], title: str) -> None:
    """`columns` are (status, rows in the file, labels of the cards to show)."""
    by_name = {c[0]: c for c in columns}
    columns = [by_name[s] for s in board_order(list(by_name))]
    if json_mode():
        emit("columns", [{"status": s, "count": n, "cards": cards} for s, n, cards in columns])
        return
    if not columns:
        console.print("[dim]No data[/dim]")
        return
    section(escape(title))
    room = (console.width or 80) - 2
    across = max(1, min(len(columns), room // _NARROWEST))
    width = min(32, room // across)
    edges = box.ASCII if charset().name == "ascii" else box.SQUARE
    for i in range(0, len(columns), across):
        part = columns[i:i + across]
        grid = Table.grid()
        for _ in part:
            grid.add_column(width=width)
        cells = []
        for status, count, cards in part:
            colour = _COLOUR.get(STATUS_KIND.get(status.strip().lower()), "blue")
            back = hue.named[colour]
            heading = f" {status} {count:,} " if rich_colour() else f"{status} ({count:,})"
            stack = [Text("  ").append(heading, style(on(back), back, True) if rich_colour()
                                       else "bold cyan")]
            stack += [Panel(Text(c), box=edges, border_style=colour) for c in cards]
            if len(cards) < count:
                stack.append(Text(f"  +{count - len(cards):,} more", style="dim"))
            cells.append(Group(*stack))
        grid.add_row(*cells)
        console.print(grid)
        console.print()

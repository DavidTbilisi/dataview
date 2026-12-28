from rich.text import Text

from dv.render.colour import hue, mix, style
from dv.render.json_out import emit, json_mode
from dv.render.theme import charset, console


def _guides() -> tuple[str, str, str, str]:
    """(branch, last branch, vertical continuation, blank) for the active charset."""
    if charset().name == "ascii":
        return "|-- ", "`-- ", "|   ", "    "
    return "├── ", "└── ", "│   ", "    "


def render_tree(rows: list[dict], path_cols: list[str], root_label: str = "Root") -> None:
    if json_mode():
        emit("rows", rows)
        return

    if not rows:
        console.print("[dim]No data[/dim]")
        return

    # Nested dict keyed by path segment, preserving sorted order.
    tree: dict = {}
    for row in rows:
        node = tree
        for col in path_cols:
            key = str(row.get(col, "?"))
            node = node.setdefault(key, {})

    branch, last, pipe, blank = _guides()

    def walk(node: dict, prefix: str, depth: int = 0, branch_colour=None) -> None:
        items = sorted(node.items())
        for i, (name, children) in enumerate(items):
            is_last = i == len(items) - 1
            # One colour per top-level branch, paler with each level down.
            colour = branch_colour or hue.series[i % len(hue.series)]
            console.print(Text.assemble(
                (prefix + (last if is_last else branch), "dim"),
                (name, style(mix(colour, hue.paper, min(0.8, depth * 0.35)), bold=bool(children)))))
            if children:
                walk(children, prefix + (blank if is_last else pipe), depth + 1, colour)

    console.print()
    console.print(f"[bold cyan]{root_label}[/bold cyan]")
    walk(tree, "")
    console.print()

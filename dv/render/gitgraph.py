"""Commits, newest first, with a line from each one down to its parents."""

import heapq
from collections import Counter
from dataclasses import dataclass, field

from rich.markup import escape
from rich.text import Text

from dv.core.errors import DvError
from dv.render.common import section
from dv.render.graph import _GLYPHS
from dv.render.json_out import emit, json_mode
from dv.render.theme import charset, console

_COLOURS = ["cyan", "magenta", "green", "yellow", "blue", "red"]
_LEFT, _RIGHT, _UP, _DOWN = 1, 2, 4, 8


@dataclass
class Commit:
    id: str
    parents: list[str]
    refs: str = ""
    message: str = ""


@dataclass
class Row:
    """One line of the drawing: which sides each lane's cell touches."""
    cells: dict[int, int] = field(default_factory=dict)     # lane -> sides
    across: set[int] = field(default_factory=set)           # gap after this lane is crossed
    commit: Commit | None = None
    lane: int = 0


def newest_first(commits: list[Commit]) -> list[Commit]:
    """Every commit before its parents, otherwise in file order.

    A file written oldest first is turned round.
    """
    at = {c.id: i for i, c in enumerate(commits)}
    links = [(i, at[p]) for i, c in enumerate(commits) for p in c.parents if p in at]
    if sum(p < i for i, p in links) > len(links) / 2:
        return newest_first(commits[::-1])
    waiting = Counter(p for _, p in links)
    ready = [i for i in range(len(commits)) if not waiting[i]]
    order = []
    while ready:
        c = commits[heapq.heappop(ready)]
        order.append(c)
        for p in c.parents:
            if p in at:
                waiting[at[p]] -= 1
                if not waiting[at[p]]:
                    heapq.heappush(ready, at[p])
    if len(order) < len(commits):
        raise DvError("Some commits are their own ancestors, so they have no order")
    return order


def layout(commits: list[Commit]) -> list[Row]:
    """Give each line of descent a lane, and a row wherever lanes join or part."""
    lanes: list[str | None] = []        # the commit each lane is heading for
    rows: list[Row] = []

    def free() -> int:
        if None in lanes:
            return lanes.index(None)
        lanes.append(None)
        return len(lanes) - 1

    def passing() -> dict[int, int]:
        return {i: _UP | _DOWN for i, c in enumerate(lanes) if c is not None}

    def join(lane: int, others: dict[int, int]) -> None:
        """A row linking `lane` with others, which touch `sides` besides the link."""
        row = Row(passing())
        row.cells[lane] = _UP | _DOWN
        for i, sides in others.items():
            row.cells[i] = sides
        for i in others:
            low, high = sorted((lane, i))
            row.across |= set(range(low, high))
        for i in (lane, *others):
            row.cells[i] |= (_LEFT if i - 1 in row.across else 0) | (
                _RIGHT if i in row.across else 0)
        rows.append(row)

    for c in commits:
        heading = [i for i, target in enumerate(lanes) if target == c.id]
        lane = heading[0] if heading else free()
        if len(heading) > 1:
            join(lane, dict.fromkeys(heading[1:], _UP))
            for i in heading[1:]:
                lanes[i] = None
        if not heading and rows and rows[-1].commit and rows[-1].lane == lane:
            rows.append(Row(passing()))     # or it would look like that commit's parent
        lanes[lane] = c.id
        rows.append(Row(passing(), commit=c, lane=lane))
        lanes[lane] = c.parents[0] if c.parents else None
        others: dict[int, int] = {}
        for p in c.parents[1:]:
            if p in lanes:
                i = lanes.index(p)
                if i != lane:
                    others[i] = _UP | _DOWN
            else:
                i = free()
                lanes[i] = p
                others[i] = _DOWN
        if others:
            join(lane, others)
    return rows


def draw(rows: list[Row]) -> list[Text]:
    plain = charset().name == "ascii"
    names = max(len(r.commit.id) for r in rows if r.commit)
    # Text starts at one column throughout, past the widest row that has any.
    edge = max(max(r.cells) for r in rows if r.commit) * 2 + 3

    def glyph(mask: int) -> str:
        return {3: "-", 12: "|"}.get(mask, "+") if plain else _GLYPHS[mask]

    lines = []
    for row in rows:
        line = Text("  ")
        for i in range(max(row.cells, default=-1) + 1):
            style = _COLOURS[i % len(_COLOURS)]
            mask = row.cells.get(i, 3 if i in row.across else 0)
            if row.commit and i == row.lane:
                line.append("*" if plain else "●", f"bold {style}")
            else:
                line.append(glyph(mask) if mask else " ", style if i in row.cells else "dim")
            line.append(charset().h if i in row.across else " ", "dim")
        if row.commit:
            c = row.commit
            line.append(" " * (edge + 2 - len(line)))
            line.append(c.id.ljust(names) + "  ", "yellow")
            if c.refs:
                line.append(f"({c.refs}) ", "bold green")
            line.append(" ".join(c.message.split()))
        line.rstrip()
        lines.append(line)
    return lines


def render_gitgraph(commits: list[Commit], limit: int, title: str) -> None:
    known = {c.id for c in commits}
    missing = {p for c in commits for p in c.parents} - known
    for c in commits:
        c.parents = [p for p in dict.fromkeys(c.parents) if p in known]
    order = newest_first(commits)
    shown = order[:max(1, limit)]
    if json_mode():
        emit("commits", shown)
        return
    if not shown:
        console.print("[dim]No commits[/dim]")
        return
    section(escape(title))
    rows = layout(shown)
    lines = draw(rows)
    for line in lines:
        console.print(line, no_wrap=True, overflow="crop")
    console.print()
    widest = max(max(r.cells, default=0) for r in rows) + 1
    if widest * 2 + 20 > (console.width or 80):
        console.print(f"  [dim]{widest} lines run side by side, so the right is cut off; "
                      "widen the terminal.[/dim]")
    if len(shown) < len(order):
        console.print(f"  [dim]The {len(shown):,} newest of {len(order):,} commits; "
                      "raise --limit for more.[/dim]")
    if missing:
        console.print(f"  [dim]{len(missing):,} parents are not in the file.[/dim]")
    if len(shown) < len(order) or missing:
        console.print()

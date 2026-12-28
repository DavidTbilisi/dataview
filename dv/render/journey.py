"""Steps and how each one felt, as a path down the page along a scale."""

from itertools import groupby

from rich.markup import escape
from rich.text import Text

from dv.render.common import fmt_num, kv_pairs, section, threshold_style
from dv.render.graph import short_name
from dv.render.json_out import emit, json_mode
from dv.render.theme import charset, console

Step = tuple[str, str, float, str]      # section, task, score, who


def scale(scores: list[float]) -> tuple[float, float]:
    """1 to 5, as is usual for a journey, unless the scores say otherwise."""
    if min(scores) >= 1 and max(scores) <= 5:
        return 1, 5
    low, high = min(0, *scores), max(scores)
    return low, high if high > low else low + 1


def draw(steps: list[Step], width: int) -> list[Text]:
    """One row per step: the path runs along it from the last score to this one."""
    low, high = scale([s[2] for s in steps])
    plain = charset().name == "ascii"
    h = charset().h
    spot = "o" if plain else "●"
    names = max(len(short_name(s[1])) for s in steps)
    lines = []
    ends = f"{fmt_num(low)}{fmt_num(high).rjust(width - len(fmt_num(low)))}"
    lines.append(Text(" " * (names + 6) + ends, style="dim"))
    before = None
    for name, group in groupby(steps, key=lambda s: s[0]):
        group = list(group)
        if name:
            # The path carries on through the heading, so it stays one line.
            line = Text(f"  {short_name(name)}".ljust(names + 6), style="bold")
            if before is not None:
                line.append(" " * before + charset().v, style="dim")
            lines.append(line)
        for _, task, score, who in group:
            share = (score - low) / (high - low)
            at = round(share * (width - 1))
            style = threshold_style(share, 0.7, 0.4)
            cells = [(" ", "")] * width
            if before is not None and before != at:
                for c in range(min(before, at), max(before, at) + 1):
                    cells[c] = h, "dim"
                cells[before] = ("+" if plain else "└" if at > before else "┘"), "dim"
            cells[at] = spot, f"bold {style}"
            line = Text(f"    {short_name(task).ljust(names)}  ")
            for ch, cell_style in cells:
                line.append(ch, cell_style)
            line.append(f"  {fmt_num(score).rjust(4)}", style=style)
            if who:
                line.append(f"  {who}", style="dim")
            lines.append(line)
            before = at
    return lines


def render_journey(steps: list[Step], total: int, title: str) -> None:
    if json_mode():
        emit("steps", [{"section": s or None, "task": t, "score": v, "who": w or None}
                       for s, t, v, w in steps])
        return
    if not steps:
        console.print("[dim]No steps with a score[/dim]")
        return
    section(escape(title))
    room = (console.width or 80) - max(len(short_name(s[1])) for s in steps) - 14
    who = min(20, max(len(s[3]) for s in steps))
    for line in draw(steps, max(10, min(41, room - who))):
        console.print(line, no_wrap=True, overflow="ellipsis" if charset().name != "ascii"
                      else "crop")
    console.print()
    worst = min(steps, key=lambda s: s[2])
    kv_pairs([("average", fmt_num(sum(s[2] for s in steps) / len(steps))),
              ("lowest", escape(f"{worst[1]} ({fmt_num(worst[2])})"))])
    if len(steps) < total:
        console.print(f"\n  [dim]First {len(steps):,} of {total:,} steps; "
                      "raise --limit for more.[/dim]")
    console.print()

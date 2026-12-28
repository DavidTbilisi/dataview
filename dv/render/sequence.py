"""Messages between participants, one line each, in the order they were sent."""

from rich.markup import escape
from rich.text import Text

from dv.render.colour import hue, on, style
from dv.render.common import section
from dv.render.graph import short_name
from dv.render.json_out import emit, json_mode
from dv.render.theme import charset, console, rich_colour

Message = tuple[str, str, str]      # sender, receiver, text


def columns(messages: list[Message], label: int) -> tuple[dict[str, int], int]:
    """Where each participant's line stands, and the total width needed.

    `label` is the most characters a message may take. A message between two
    participants needs room for its text whatever stands in between.
    """
    names = list(dict.fromkeys(n for a, b, _ in messages for n in (a, b)))
    at = {n: i for i, n in enumerate(names)}
    half = [(len(short_name(n, max(label, 8))) + 2) // 2 for n in names]
    room = [[0] * len(names) for _ in names]
    right = [half[i] + 1 for i in range(len(names))]
    for a, b, text in messages:
        i, j = sorted((at[a], at[b]))
        size = len(short_name(text, label))
        if i == j:
            right[i] = max(right[i], size + 5)
        else:
            room[i][j] = max(room[i][j], size + 7)
    x: list[int] = []
    for j in range(len(names)):
        need = [half[0]]
        if j:
            need = [x[j - 1] + half[j - 1] + half[j] + 2, x[j - 1] + right[j - 1]]
        x.append(max(need + [x[i] + room[i][j] for i in range(j)]))
    return dict(zip(names, x, strict=True)), max(p + r for p, r in zip(x, right, strict=True)) + 1


def draw(messages: list[Message], x: dict[str, int], label: int) -> list[Text]:
    """The diagram: names, one line per message (two to oneself), names again."""
    plain = charset().name == "ascii"
    h, v = charset().h, charset().v
    turn, back = ("+", "+") if plain else ("┐", "┘")
    right, left = (">", "<") if plain else ("▶", "◀")
    width = max(x.values()) + 1

    def line(put: list[tuple[int, str, str]]) -> Text:
        cells = [(" ", "")] * width
        for p in x.values():
            cells[p] = (v, "dim")
        for start, text, how in put:
            cells += [(" ", "")] * (start + len(text) - len(cells))
            for k, ch in enumerate(text):
                cells[start + k] = (ch, how)
        out = Text("  ")
        while cells and cells[-1] == (" ", ""):
            cells.pop()
        for ch, how in cells:
            out.append(ch, how)
        return out

    names = []
    colour = {n: hue.series[i % len(hue.series)] for i, n in enumerate(x)}
    for n, p in x.items():
        name, own = short_name(n, max(label, 8)), colour[n]
        box, how = ((f" {name} ", style(on(own), own, True)) if rich_colour()
                    else (f"[{name}]", "bold cyan"))
        names.append((p - len(box) // 2, box, how))
    lines = [line(names)]
    for a, b, text in messages:
        text = short_name(text, label)
        how = style(colour[a])          # a message is in its sender's colour
        if a == b:
            lines.append(line([(x[a] + 1, h * 2 + turn, how), (x[a] + 5, text, "")]))
            lines.append(line([(x[a] + 1, left + h + back, how)]))
            continue
        lo, hi = sorted((x[a], x[b]))
        body = (f" {text} " if text else "").center(hi - lo - 3, h)
        body = h + body + right if x[a] == lo else left + body + h
        lines.append(line([(lo + 1, body, how)]))
    return [*lines, line(names)]


def render_sequence(messages: list[Message], total: int, title: str) -> None:
    if json_mode():
        emit("messages", [{"source": a, "target": b, "label": t} for a, b, t in messages])
        return
    if not messages:
        console.print("[dim]No messages[/dim]")
        return
    section(escape(title))
    room = (console.width or 80) - 2
    longest = max(len(" ".join(t.split())) for _, _, t in messages)
    for label in range(min(longest, 60), min(longest, 6) - 1, -1):
        x, width = columns(messages, label)
        if width <= room:
            for text in draw(messages, x, label):
                console.print(text, no_wrap=True)
            break
    else:
        console.print("  [dim]Too many participants to draw side by side; "
                      "narrow it with --where.[/dim]\n")
        for a, b, text in messages:
            console.print(Text.assemble("  ", (a, "bold cyan"), f" {charset().arrow} ",
                                        (b, "bold cyan"), f": {text}" if text else ""))
    if len(messages) < total:
        console.print(f"\n  [dim]First {len(messages):,} of {total:,} messages; "
                      "raise --limit for more.[/dim]")
    console.print()

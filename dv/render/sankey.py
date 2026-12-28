"""Flows drawn as bands whose thickness is the amount flowing.

Nodes stand in columns, each as tall as what passes through it. A band leaves
its node level with it, then curves to where it arrives. A link that skips a
column gets an unnamed node there, so its band has a path of its own.
"""

from collections import defaultdict
from dataclasses import dataclass, field

from rich.markup import escape
from rich.text import Text

from dv.core.flow import Flow, Key
from dv.render.colour import hue, mix, on, style
from dv.render.common import fmt_num, section, subsection
from dv.render.graph import _break_loops, _reorder, short_name
from dv.render.json_out import emit, json_mode
from dv.render.theme import charset, console, rich_colour

_COLOURS = ["cyan", "magenta", "green", "yellow", "blue", "red"]
_CURVE = 4                  # least width in which a band can change rows
_TEXTURES = {"ascii": ":=.+~-", "unicode": "░▒"}


@dataclass(eq=False)
class _Node:
    name: str | None            # None: a band passing through this column
    layer: int
    label: str = ""
    look: int = 0               # which colour and texture its bands have
    out: list["_Node"] = field(default_factory=list)
    into: list["_Node"] = field(default_factory=list)
    at: float = 0
    top: int = 0
    rows: int = 0


@dataclass(eq=False)
class _Band:
    a: _Node
    b: _Node
    value: float
    rows: int = 0
    start: int = 0              # first row where it leaves, and where it arrives
    end: int = 0


def build(links: list[tuple[Key, Key, float]]) -> tuple[list[list[_Node]], list[_Band]]:
    """Columns of nodes, and the bands between neighbouring columns."""
    out, into = defaultdict(list), defaultdict(list)
    for a, b, v in links:
        out[a].append((b, v))
        into[b].append((a, v))
    keys = list(dict.fromkeys(k for a, b, _ in links for k in (a, b)))
    _, _, order = _break_loops(keys, [(a, b) for a, b, _ in links])
    depth: dict[Key, int] = {}
    for k in order:
        depth[k] = max((depth[a] + 1 for a, _ in into[k]), default=0)
    layers: list[list[_Node]] = [[] for _ in range(max(depth.values()) + 1)]
    node = {}
    for i, k in enumerate(keys):
        amount = max(sum(v for _, v in out[k]), sum(v for _, v in into[k]))
        node[k] = _Node(k[1], depth[k], f"{short_name(k[1])} {fmt_num(amount)}", i)
        layers[depth[k]].append(node[k])
    bands = []
    for a, b, v in links:
        here = node[a]
        while here.layer < depth[b] - 1:
            step = _Node(None, here.layer + 1, look=here.look)
            layers[step.layer].append(step)
            bands.append(_Band(here, step, v))
            here = step
        bands.append(_Band(here, node[b], v))
    for band in bands:
        band.a.out.append(band.b)
        band.b.into.append(band.a)
    _reorder(layers)
    return layers, bands


def arrange(layers: list[list[_Node]], bands: list[_Band], height: int) -> int:
    """Give everything its rows, and return how many are used.

    One scale serves the whole drawing. Every band gets at least one row, so
    many tiny flows can make it taller than `height`.
    """
    through = [sum(b.value for b in bands if b.a.layer == i or
                   (i == len(layers) - 1 and b.b.layer == i)) for i in range(len(layers))]
    scale = min(max(1, height - len(layer) + 1) / t
                for layer, t in zip(layers, through, strict=True))
    leaving, arriving = defaultdict(list), defaultdict(list)
    for band in bands:
        band.rows = max(1, round(band.value * scale))
        leaving[id(band.a)].append(band)
        arriving[id(band.b)].append(band)
    for layer in layers:
        for n in layer:
            n.rows = max(sum(b.rows for b in leaving[id(n)]), sum(b.rows for b in arriving[id(n)]))

    def settle(layer: list[_Node], want: list[float]) -> None:
        tops, floor = [], 0
        for n, w in zip(layer, want, strict=True):
            tops.append(max(floor, round(w)))
            floor = tops[-1] + n.rows + 1
        limit = total + 1
        for i in range(len(layer) - 1, -1, -1):     # push back up what fell off the end
            tops[i] = min(tops[i], limit - layer[i].rows - 1)
            limit = tops[i]
        for n, t in zip(layer, tops, strict=True):
            n.top = t

    total = max(sum(n.rows + 1 for n in layer) - 1 for layer in layers)
    for layer in layers:
        settle(layer, [0] * len(layer))
    for _ in range(4):
        for near, seq in ((leaving, layers[-2::-1]), (arriving, layers[1:])):
            for layer in seq:
                want = []
                for n in layer:
                    others = [(b.b if near is leaving else b.a, b.rows) for b in near[id(n)]]
                    weight = sum(r for _, r in others)
                    middle = sum((m.top + m.rows / 2) * r for m, r in others)
                    want.append(middle / weight - n.rows / 2 if weight else n.top)
                settle(layer, want)

    for layer in layers:
        for n in layer:
            row = n.top
            for b in sorted(leaving[id(n)], key=lambda b: b.b.top):
                b.start, row = row, row + b.rows
            row = n.top
            for b in sorted(arriving[id(n)], key=lambda b: (b.a.top, b.start)):
                b.end, row = row, row + b.rows
    return total


def path(band: _Band, lead: int, width: int) -> list[range]:
    """The rows a band covers in each character column between its two nodes."""
    tops = []
    for x in range(width):
        f = min(1, max(0, (x - lead + 1) / max(1, width - lead - 1)))
        tops.append(round(band.start + (band.end - band.start) * f * f * (3 - 2 * f)))
    # On a steep part it also covers the rows it moved through, so it never breaks.
    return [range(min(a + band.rows, b) if a < b else b, max(b + band.rows, a + 1))
            for a, b in zip([band.start, *tops], tops, strict=False)]


def columns(layers: list[list[_Node]], width: int) -> tuple[list[int], list[int], int]:
    """Where each column of nodes stands, how wide its labels are, and the room
    each band gets to curve in - which is below `_CURVE` if they do not fit."""
    labels = [max((len(n.label) + 2 for n in layer if n.name), default=0) for layer in layers]
    curve = (width - len(layers) - sum(labels)) // (len(layers) - 1)
    at = [0]
    for lead in labels[:-1]:
        at.append(at[-1] + 1 + lead + curve)
    return at, labels, curve


def draw(layers: list[list[_Node]], bands: list[_Band], rows: int, width: int) -> list[Text]:
    at, labels, _ = columns(layers, width)
    canvas: dict[tuple[int, int], tuple[str, object]] = {}
    flowing: dict[tuple[int, int], tuple[int, int, int]] = {}
    blend = rich_colour()
    texture = _TEXTURES[charset().name]
    for band in sorted(bands, key=lambda b: -b.rows):       # thin ones stay visible on top
        look = band.a.look
        i = band.a.layer
        x0 = at[i] + 1
        start, end = (hue.named[_COLOURS[n.look % len(_COLOURS)]] for n in (band.a, band.b))
        length = at[i + 1] - x0
        for x, covered in enumerate(path(band, labels[i], length)):
            for r in covered:
                if blend:           # shades from one node's colour into the other's
                    colour = mix(hue.night, mix(start, end, x / max(1, length - 1)), 0.5)
                    spot = r, x0 + x
                    if spot in flowing:
                        colour = mix(flowing[spot], colour, 0.6)
                    flowing[spot] = colour
                    canvas[spot] = charset().solid, style(colour)
                    continue
                canvas[r, x0 + x] = texture[look % len(texture)], _COLOURS[look % len(_COLOURS)]
    for layer in layers:
        for n in layer:
            x = at[n.layer]
            colour = _COLOURS[n.look % len(_COLOURS)]
            for r in range(n.top, n.top + n.rows):
                canvas[r, x] = ((charset().solid, f"bold {colour}") if n.name else
                                (charset().solid,
                                 style(mix(hue.night, hue.named[colour], 0.5))) if blend
                                else (texture[n.look % len(texture)], colour))
            if n.name:
                # One ink for the whole label, though the colour behind it may shift.
                row = n.top + (n.rows - 1) // 2
                end = flowing.get((row, x + len(n.label)))
                ink = on(end) if end else hue.paper
                for k, ch in enumerate(f" {n.label} "):
                    spot = row, x + 1 + k
                    back = flowing.get(spot)
                    canvas[spot] = ch, style(ink, back, True)
    lines = []
    for r in range(rows):
        line = Text("  ")
        for x in range(width):
            line.append(*canvas.get((r, x), (" ", "")))
        line.rstrip()
        lines.append(line)
    return lines


def render_sankey(flow: Flow, title: str) -> None:
    if json_mode():
        emit("links", [{"source": a, "target": b, "stage": i, "value": v}
                       for (i, a), (_, b), v in flow.links])
        return
    if not flow.links:
        console.print("[dim]No flows with an amount above zero[/dim]")
        return
    section(escape(title))
    keys = list(dict.fromkeys(k for a, b, _ in flow.links for k in (a, b)))
    _, loops, _ = _break_loops(keys, [(a, b) for a, b, _ in flow.links])
    looped = set(loops)
    drawn = [link for link in flow.links if link[:2] not in looped]
    room = (console.width or 80) - 2
    if drawn:
        layers, bands = build(drawn)
        _, labels, curve = columns(layers, room)
        if curve < _CURVE:
            wanted = sum(labels) + len(layers) + _CURVE * (len(layers) - 1) + 2
            console.print(f"  [dim]Drawing {len(layers)} columns of nodes needs a terminal "
                          f"{wanted} characters wide.[/dim]\n")
            _print_list(drawn)
        else:
            for line in draw(layers, bands, arrange(layers, bands, 24), room):
                console.print(line, no_wrap=True)
            console.print()
    if loops:
        subsection("loops back")
        _print_list([link for link in flow.links if link[:2] in looped])
    if len(flow.links) < flow.total_links:
        console.print(f"  [dim]The {len(flow.links):,} largest of {flow.total_links:,} flows, and "
                      "totals of those only; raise --limit for more.[/dim]\n")
    if flow.skipped:
        console.print(f"  [dim]{flow.skipped:,} rows with a negative or blank amount "
                      "are left out.[/dim]\n")


def _print_list(links: list[tuple[Key, Key, float]]) -> None:
    for (_, a), (_, b), v in links:
        console.print(Text.assemble("  ", (a, "bold cyan"), f" {charset().arrow} ",
                                    (b, "bold cyan"), f"  {fmt_num(v)}"))
    console.print()

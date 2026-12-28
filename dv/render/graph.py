"""Node-and-link diagrams, laid out in layers.

The layout works in two abstract axes: *along* (the direction links flow) and
*across* it. Left-to-right and top-down drawings are the same layout with the
axes swapped, so whichever fits the terminal is used.

Every link enters its target at a point of its own and the only lines that ever
join are those leaving one source, so a line can always be followed to exactly
the nodes it links. Where two lines cross, one is drawn unbroken over the other.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import pairwise
from math import floor

from rich.markup import escape
from rich.text import Text

from dv.core.graph import Graph
from dv.render.colour import hue, mix, on, style
from dv.render.common import kv_pairs, section, subsection
from dv.render.json_out import emit, json_mode
from dv.render.theme import charset, console, rich_colour

_MAX_NAME = 24

# Which sides of a cell a line touches.
_BACK, _FWD, _LESS, _MORE = 1, 2, 4, 8      # along -/+, across -/+
_GLYPHS = {3: "─", 12: "│", 10: "┌", 9: "┐", 6: "└", 5: "┘",
           14: "├", 13: "┤", 11: "┬", 7: "┴", 15: "┼"}


@dataclass
class _Node:
    name: str | None            # None: a long link passing through this layer
    layer: int
    out: list["_Node"] = field(default_factory=list)
    into: list["_Node"] = field(default_factory=list)
    at: float = 0               # position across the flow
    lo: int = 0                 # extent across, relative to `at`
    hi: int = 0

    def entries(self) -> dict[int, int]:
        """Where each incoming link arrives across the flow, by id of its origin.

        Offsets are even so that a layer's entry points all share a parity.
        """
        first = -2 * ((len(self.into) - 1) // 2)
        order = sorted(self.into, key=lambda n: n.at)
        return {id(n): int(self.at) + first + 2 * i for i, n in enumerate(order)}


def _break_loops(nodes: list[str], links: list[tuple[str, str]]):
    """Split links into those that can all flow one way, and those that loop back.

    Returns (forward, loops, order), with `order` a topological order.
    """
    out = defaultdict(list)
    for a, b in links:
        out[a].append(b)
    entered = {b for a, b in links if a != b}
    state: dict[str, int] = {}              # 1 on the current path, 2 finished
    forward, loops, finished = [], [], []
    for root in sorted(nodes, key=lambda n: n in entered):
        if root in state:
            continue
        state[root] = 1
        stack = [(root, iter(out[root]))]
        while stack:
            a, targets = stack[-1]
            for b in targets:
                (loops if state.get(b) == 1 else forward).append((a, b))
                if b not in state:
                    state[b] = 1
                    stack.append((b, iter(out[b])))
                    break
            else:
                state[a] = 2
                finished.append(a)
                stack.pop()
    return forward, loops, finished[::-1]


def _components(nodes: list[str], links: list[tuple[str, str]]) -> list[list[str]]:
    near = defaultdict(set)
    for a, b in links:
        near[a].add(b)
        near[b].add(a)
    seen: set[str] = set()
    groups = []
    for n in nodes:
        if n in seen:
            continue
        seen.add(n)
        group = [n]
        for m in group:                     # grows as it is walked
            new = near[m] - seen
            seen |= new
            group += sorted(new)
        groups.append(group)
    return sorted(groups, key=len, reverse=True)


def _layers(order: list[str], links: list[tuple[str, str]]) -> list[list[_Node]]:
    """Put each node after everything linking to it, and route long links."""
    out, into = defaultdict(list), defaultdict(list)
    for a, b in links:
        out[a].append(b)
        into[b].append(a)
    depth: dict[str, int] = {}
    for n in order:
        depth[n] = max((depth[p] + 1 for p in into[n]), default=0)
    for n in order:                         # a start node sits next to what it feeds
        if not into[n] and out[n]:
            depth[n] = min(depth[t] for t in out[n]) - 1

    layers: list[list[_Node]] = [[] for _ in range(max(depth.values()) + 1)]
    node = {n: _Node(n, depth[n]) for n in order}
    in_file_order = dict.fromkeys(n for link in links for n in link)
    for n in in_file_order or order:
        layers[depth[n]].append(node[n])
    for n in order:
        # One line per source runs through the layers in between, however many
        # of its links need it.
        carrier = node[n]
        for t in sorted(out[n], key=depth.__getitem__):
            while carrier.layer < depth[t] - 1:
                step = _Node(None, carrier.layer + 1)
                layers[step.layer].append(step)
                carrier.out.append(step)
                step.into.append(carrier)
                carrier = step
            carrier.out.append(node[t])
            node[t].into.append(carrier)
    return layers


def _reorder(layers: list[list[_Node]]) -> None:
    """Order each layer by the average place of its neighbours, to cut crossings."""
    def sweep(seq, side):
        for layer in seq:
            for n in layer:
                near = getattr(n, side)
                if near:
                    n.at = sum(m.at for m in near) / len(near)
            layer.sort(key=lambda n: n.at)
            for i, n in enumerate(layer):
                n.at = i

    for layer in layers:
        for i, n in enumerate(layer):
            n.at = i
    for _ in range(8):
        sweep(layers[1:], "into")
        sweep(layers[-2::-1], "out")
    sweep(layers[1:], "into")


def _place(layers: list[list[_Node]], gap: int) -> None:
    """Pull each node level with its neighbours, keeping the order and spacing."""
    def settle(layer, side=None):
        want = []
        for n in layer:
            near = getattr(n, side) if side else ()
            want.append(sum(m.at for m in near) / len(near) if near else n.at)
        need = [0] + [(a.hi - b.lo + gap + 1) // 2 * 2
                      for a, b in pairwise(layer)]
        down, up = want[:], want[:]
        for i in range(1, len(layer)):
            down[i] = max(want[i], down[i - 1] + need[i])
        for i in range(len(layer) - 2, -1, -1):
            up[i] = min(want[i], up[i + 1] - need[i + 1])
        # Both keep the spacing, so their average does too, without the bias.
        for n, a, b in zip(layer, down, up, strict=True):
            n.at = 2 * floor((a + b) / 4 + 0.5)     # round() would break the spacing

    for layer in layers:
        settle(layer)
    for _ in range(6):
        for layer in layers[-2::-1]:
            settle(layer, "out")
        for layer in layers[1:]:
            settle(layer, "into")


def _tracks(layer: list[_Node]) -> dict[int, int] | None:
    """Assign each source a track in the gap after its layer, by node id.

    A link arriving level with another source has to turn after that source's own
    line has, or the two would run together. None if those orders contradict.
    """
    ends = {id(n): [t.entries()[id(n)] for t in n.out] for n in layer}
    turning = [n for n in layer if any(e != n.at for e in ends[id(n)])]
    before = {id(n): [m for m in turning if m is not n and m.at in ends[id(n)]]
              for n in turning}
    track: dict[int, int] = {}
    spans: list[list[tuple[int, int]]] = []
    while len(track) < len(turning):
        ready = [n for n in turning if id(n) not in track
                 and all(id(m) in track for m in before[id(n)])]
        if not ready:
            return None
        for n in ready:
            lo, hi = min(n.at, *ends[id(n)]), max(n.at, *ends[id(n)])
            i = max((track[id(m)] + 1 for m in before[id(n)]), default=0)
            while i < len(spans) and any(lo <= b and a <= hi for a, b in spans[i]):
                i += 1
            while len(spans) <= i:
                spans.append([])
            spans[i].append((lo, hi))
            track[id(n)] = i
    return track


def short_name(name: str, most: int = _MAX_NAME) -> str:
    # shortcut: assumes one column per character, so wide scripts (CJK, emoji)
    # misalign; use rich.cells when a file needs it.
    name = " ".join(name.split())
    dots = "..." if charset().name == "ascii" else "…"
    return name if len(name) <= most else name[:most - len(dots)] + dots


Canvas = dict[tuple[int, int], tuple[str, str]]     # (row, column) -> glyph, style


def groups(nodes: list[str], links: list[tuple[str, str]]) -> dict[str, int]:
    """Number each node's group, so that nodes in one are linked more than chance would give.

    Joins, again and again, the two groups that gain most by it (greedy modularity).
    shortcut: looks at every pair of linked groups for each join, so it is quadratic;
    keep the gains in a heap if thousands of nodes are ever drawn.
    """
    member = {name: [name] for name in nodes}
    degree: Counter = Counter()
    between: Counter = Counter()
    for a, b in links:
        degree[a] += 1
        degree[b] += 1
        if a != b:
            between[tuple(sorted((a, b)))] += 1
    twice = 2 * len(links)
    while between:
        gain, (keep, gone) = max(
            ((n - degree[a] * degree[b] / twice, (a, b)) for (a, b), n in between.items()),
            key=lambda found: found[0])
        if gain <= 0:
            break
        member[keep] += member.pop(gone)
        degree[keep] += degree.pop(gone)
        merged: Counter = Counter()
        for (a, b), n in between.items():
            a, b = (keep if x == gone else x for x in (a, b))
            if a != b:
                merged[tuple(sorted((a, b)))] += n
        between = merged
    of = {name: root for root, names in member.items() for name in names}
    number: dict[str, int] = {}
    return {name: number.setdefault(of[name], len(number)) for name in nodes}


def layout(order: list[str], links: list[tuple[str, str]], down: bool,
           focus: str | None = None, bodies: dict[str, list[str]] | None = None,
           group: dict[str, int] | None = None) -> Canvas:
    """Draw one connected, loop-free group of nodes.

    `bodies` gives lines to show under a node's name, when not drawing `down`;
    `group` numbers the colour of each.
    """
    text_of = {n: [short_name(n), *(bodies or {}).get(n, [])] for n in order}
    wide = {n: max(map(len, lines)) + 2 for n, lines in text_of.items()}
    # In colour a node is a filled label, in the colour of its group.
    filled = rich_colour()
    opening, closing = "  " if filled else "[]"
    group = group or {}
    layers = _layers(order, links)
    _reorder(layers)
    for layer in layers:
        for n in layer:
            if n.name is None:
                continue
            ports = n.entries().values()
            n.lo = min(ports, default=int(n.at)) - int(n.at)
            n.hi = max(ports, default=int(n.at)) - int(n.at)
            if down:
                n.lo = min(n.lo - 1, -(wide[n.name] // 2))
                n.hi = max(n.hi + 1, wide[n.name] + n.lo - 1)
            else:
                lines = len(text_of[n.name])
                n.lo = min(n.lo, -((lines - 1) // 2))
                n.hi = max(n.hi, lines + n.lo - 1)
    _place(layers, gap=3 if down else 2)

    tracks = []
    for layer, after in pairwise(layers):
        t = _tracks(layer)
        if t is None:
            # Off by one, no link arrives level with a source, so no order is
            # needed: positions within a layer are all of one parity.
            for n in after:
                n.at += 1
            t = _tracks(layer)
        tracks.append(t)

    cells: dict[tuple[int, int], int] = defaultdict(int)    # lines, in (along, across)
    under: dict[tuple[int, int], int] = {}                  # hidden where lines cross
    marks: Canvas = {}
    step = 1 if down else 2
    start = 0
    for i, layer in enumerate(layers):
        size = 1 if down else max((wide[n.name] for n in layer if n.name), default=1)
        track = tracks[i] if i < len(tracks) else {}
        count = max(track.values(), default=-1) + 1
        end = start + size + (1 + step * count if count else step) + (0 if down else 1)
        for n in layer:
            at = int(n.at)
            edge = start
            if n.name is not None:
                lines, how = text_of[n.name], "bold yellow" if n.name == focus else "bold cyan"
                inner = "default"
                if filled:
                    back = (hue.glow if n.name == focus
                            else hue.series[group.get(n.name, 0) % len(hue.series)])
                    how = style(on(back), back, True)
                    inner = style(hue.paper, mix(hue.night, back, 0.3))
                if down:
                    width = n.hi - n.lo + 1
                    for k, ch in enumerate(f"{opening}{lines[0].center(width - 2)}{closing}"):
                        marks[start, at + n.lo + k] = ch, how
                else:
                    # A lone name sits level with its line; one with a body starts at the top.
                    first = at if len(lines) == 1 else at + n.lo
                    for c in range(at + n.lo, at + n.hi + 1):
                        i = c - first
                        body = lines[i] if 0 <= i < len(lines) else ""
                        for k, ch in enumerate(f"{opening}{body.ljust(wide[n.name] - 2)}{closing}"):
                            # Without a fill, the brackets are what marks the node out.
                            own = i == 0 or (not filled and k in (0, wide[n.name] - 1))
                            marks[start + k, c] = ch, how if own else inner
                edge += 1 if down else wide[n.name]
            if not n.out:
                continue
            turn = start + size + 1 + step * track[id(n)] if id(n) in track else end
            for a in range(edge, turn):
                cells[a, at] |= _BACK | _FWD
            ends = [t.entries()[id(n)] for t in n.out]
            if id(n) in track:
                lo, hi = min(at, *ends), max(at, *ends)
                for c in range(lo, hi + 1):
                    under[turn, c] = (_LESS if c > lo else 0) | (_MORE if c < hi else 0)
                cells[turn, at] |= _BACK | under[turn, at]
                for c in ends:
                    cells[turn, c] |= _FWD | under[turn, c]
                    for a in range(turn + 1, end + 1):
                        cells[a, c] |= _BACK | _FWD
            for t, c in zip(n.out, ends, strict=True):
                cells[end, c] |= _BACK | _FWD
                if t.name is not None:
                    head = charset().trend_down if down else (
                        ">" if charset().name == "ascii" else charset().arrow)
                    marks[end, c] = head, "default"
        start = end + 1

    ascii_only = charset().name == "ascii"
    canvas: Canvas = {}
    for pos, mask in {**under, **cells}.items():
        if down:        # swap the axes of the sides too
            mask = (mask & 3) << 2 | mask >> 2
        glyph = _GLYPHS[mask]
        if ascii_only:
            glyph = {"─": "-", "│": "|"}.get(glyph, "+")
        canvas[pos] = glyph, "dim"
    canvas |= marks
    top = min(c for _, c in canvas)
    return {((a, c - top) if down else (c - top, a)): v for (a, c), v in canvas.items()}


def _size(canvas: Canvas) -> tuple[int, int]:
    return max(r for r, _ in canvas) + 1, max(c for _, c in canvas) + 1


def _print(canvas: Canvas) -> None:
    rows, _ = _size(canvas)
    ends = {}
    for r, c in canvas:
        ends[r] = max(c, ends.get(r, 0))
    for r in range(rows):
        line = Text("  ")
        for c in range(ends.get(r, -1) + 1):
            line.append(*canvas.get((r, c), (" ", None)))
        console.print(line)
    console.print()


def _print_list(order: list[str], links: list[tuple[str, str]]) -> None:
    """The same links as text, for a group too wide to draw either way."""
    out = defaultdict(list)
    for a, b in links:
        out[a].append(b)
    for a in order:
        if out[a]:
            console.print(Text.assemble("  ", (a, "bold cyan"), f" {charset().arrow} ",
                                        ", ".join(out[a])))
    console.print()


def emit_graph(graph: Graph) -> bool:
    """Handle the cases with nothing to draw: --json, and a file with no links."""
    if json_mode():
        ins, outs = Counter(b for _, b, _ in graph.links), Counter(a for a, _, _ in graph.links)
        emit("graph", {
            "nodes": [{"name": n, "in": ins[n], "out": outs[n]} for n in graph.nodes],
            "links": [{"source": a, "target": b, "count": n} for a, b, n in graph.links],
            "total_nodes": graph.total_nodes,
            "total_links": graph.total_links,
        })
        return True
    if not graph.links:
        console.print("[dim]No links[/dim]")
        return True
    return False


def graph_summary(graph: Graph) -> None:
    degree = Counter(n for a, b, _ in graph.links for n in (a, b))
    kv_pairs([
        ("nodes", f"{len(graph.nodes):,} of {graph.total_nodes:,}"),
        ("links", f"{len(graph.links):,} of {graph.total_links:,}"),
        ("most connected", escape(", ".join(f"{n} ({k})" for n, k in degree.most_common(3)))),
    ])
    if graph.focus is None and len(graph.nodes) < graph.total_nodes:
        console.print("\n  [dim]Showing the most connected nodes; "
                      "raise --limit, or focus with --node.[/dim]")
    console.print()


def render_graph(graph: Graph, title: str) -> None:
    if emit_graph(graph):
        return
    section(escape(title))
    links = [(a, b) for a, b, _ in graph.links]
    _, loops, order = _break_loops(graph.nodes, links)
    forward = [link for link in links if link not in set(loops)]
    room = (console.width or 80) - 2
    colours = groups(graph.nodes, links)
    for component in _components(graph.nodes, links):
        members = set(component)
        part = [n for n in order if n in members]
        own = [link for link in forward if link[0] in members]
        drawings = [layout(part, own, down, graph.focus, group=colours) for down in (False, True)]
        fitting = [d for d in drawings if _size(d)[1] <= room]
        if fitting:
            _print(min(fitting, key=lambda d: _size(d)[0]))
        else:
            console.print("  [dim]Too wide to draw; focus on part of it with --node.[/dim]")
            _print_list(part, own)

    if loops:
        subsection("loops back")
        _print_list(order, loops)
    graph_summary(graph)

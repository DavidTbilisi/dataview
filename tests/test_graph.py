"""The graph drawing must say exactly what the data says.

`trace` follows the drawn lines from each node to the arrowheads they reach, so
these compare what a reader would see with the links that were asked for.
"""

import random
from collections import defaultdict

import pytest

from dv.core.detect import make_datasource
from dv.core.errors import DvError
from dv.core.graph import load_graph
from dv.render.graph import _GLYPHS, _break_loops, _components, layout
from dv.render.theme import set_charset

SIDES = {g: m for m, g in _GLYPHS.items()}      # left 1, right 2, up 4, down 8
MOVES = {1: (0, -1, 2), 2: (0, 1, 1), 4: (-1, 0, 8), 8: (1, 0, 4)}


@pytest.fixture(autouse=True)
def unicode_charset():
    set_charset(True)
    yield
    set_charset(False)


def trace(canvas, down: bool) -> set[tuple[str, str]]:
    """Every (source, target) pair the drawn lines connect."""
    owner = {}
    for (r, c), (ch, style) in canvas.items():
        if ch == "[" and style.startswith("bold"):
            end = c
            while canvas[r, end][0] != "]":
                end += 1
            text = "".join(canvas[r, k][0] for k in range(c + 1, end)).strip()
            rows = [r]
            if not text:        # an unnamed row of a tall box: find its name
                for step in (-1, 1):
                    q = r
                    while not text and canvas.get((q, c), ("",))[0] == "[":
                        q += step
                        if (q, c) in canvas:
                            text = "".join(canvas[q, k][0] for k in range(c + 1, end)
                                           if (q, k) in canvas).strip()
            for q in rows:
                for k in range(c, end + 1):
                    owner[q, k] = text

    found = set()
    ahead = 8 if down else 2
    for (r, c), name in owner.items():
        dr, dc, back = MOVES[ahead]
        first = (r + dr, c + dc)
        if first in owner or not SIDES.get(canvas.get(first, ("",))[0], 0) & back:
            continue
        stack, seen = [(first, ahead)], set()
        while stack:
            pos, way = stack.pop()
            if (pos, way) in seen:
                continue
            seen.add((pos, way))
            dr, dc, back = MOVES[way]
            glyph = canvas[pos][0]
            if glyph in "→↓":
                found.add((name, owner[pos[0] + dr, pos[1] + dc]))
                continue
            sides = SIDES[glyph]
            if not sides & back:            # passing under a crossing line
                stack.append(((pos[0] + dr, pos[1] + dc), way))
                continue
            for side, (sr, sc, _) in MOVES.items():
                if sides & side and side != back:
                    stack.append(((pos[0] + sr, pos[1] + sc), side))
    return found


@pytest.mark.parametrize("down,lines", [(False, 0), (True, 0), (False, 4)],
                         ids=["right", "down", "with bodies"])
def test_drawn_lines_match_the_links(down, lines):
    rng = random.Random(7)
    for _ in range(150):
        n = rng.randint(2, 14)
        names = [f"n{i}" if i % 3 else f"a longer name {i}" for i in range(n)]
        links = list({(rng.choice(names), rng.choice(names)) for _ in range(rng.randint(1, 24))})
        links.sort()
        nodes = list(dict.fromkeys(x for link in links for x in link))
        forward, loops, order = _break_loops(nodes, links)
        assert sorted(forward + loops) == links
        drawn = set()
        for group in _components(nodes, links):
            own = [link for link in forward if link[0] in group]
            # Every line of a body repeats the name, so `trace` can tell whose box it is.
            bodies = {x: [x] * rng.randint(0, lines) for x in group}
            canvas = layout([x for x in order if x in group], own, down, bodies=bodies)
            drawn |= trace(canvas, down)
        assert drawn == set(forward), links


def test_names_never_overlap():
    links = [("hub", f"spoke number {i}") for i in range(12)]
    nodes = ["hub", *(b for _, b in links)]
    for down in (False, True):
        canvas = layout(nodes, links, down)
        rows = defaultdict(str)
        for r, c in sorted(canvas):
            rows[r] += canvas[r, c][0]
        text = "\n".join(rows.values())
        assert all(f"[{b}]" in text for _, b in links)
        assert text.index("number 0]") < text.index("number 5]") < text.index("number 11]")


def test_loops_are_kept_apart():
    forward, loops, _ = _break_loops(["todo", "doing", "done"], [
        ("todo", "doing"), ("doing", "done"), ("done", "todo"), ("done", "done")])
    assert forward == [("todo", "doing"), ("doing", "done")]
    assert loops == [("done", "todo"), ("done", "done")]


def _source(tmp_path, text):
    path = tmp_path / "g.csv"
    path.write_text(text)
    return make_datasource(path)


def test_repeated_and_blank_links(tmp_path):
    g = load_graph(_source(tmp_path, "s,t\na,b\na,b\nb,c\n,c\na,\n"), "s", "t", 30)
    assert g.links == [("a", "b", 2), ("b", "c", 1)]
    assert (g.total_nodes, g.total_links) == (3, 2)


def test_limit_and_focus(tmp_path):
    ds = _source(tmp_path, "s,t\na,b\nb,c\nc,d\nd,e\nb,x\n")
    assert set(load_graph(ds, "s", "t", 30, node="b").nodes) == {"a", "b", "c", "x"}
    assert set(load_graph(ds, "s", "t", 30, node="e", depth=2).nodes) == {"c", "d", "e"}
    assert len(load_graph(ds, "s", "t", 3).nodes) <= 3
    with pytest.raises(DvError, match="No node 'zz'"):
        load_graph(ds, "s", "t", 30, node="zz")

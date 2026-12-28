"""sequence, kanban, sankey and er: the drawing must agree with the data."""

import random
import sqlite3
from collections import defaultdict
from itertools import pairwise

import duckdb
import pytest

from dv.core.detect import make_datasource
from dv.core.er import key_graph, load_schema
from dv.core.errors import DvError
from dv.core.flow import OTHER, linked_flow, parts, staged_flow
from dv.render.city import draw as draw_city
from dv.render.city import room_for
from dv.render.gitgraph import Commit, newest_first
from dv.render.gitgraph import layout as git_layout
from dv.render.graph import _break_loops, short_name
from dv.render.journey import draw as draw_journey
from dv.render.journey import scale
from dv.render.kanban import board_order
from dv.render.quadrant import draw as draw_quadrant
from dv.render.quadrant import zone
from dv.render.radar import corner
from dv.render.radar import draw as draw_radar
from dv.render.sankey import arrange, build, path
from dv.render.sequence import columns, draw
from dv.render.theme import set_charset
from dv.render.treemap import draw as draw_tiles
from dv.render.treemap import tile
from tests.test_cli import app, run, runner


@pytest.fixture(autouse=True)
def plain_characters():
    """The drawing functions are traced in ASCII; `run` picks the default for itself."""
    set_charset(False)


def _csv(tmp_path, text):
    file = tmp_path / "d.csv"
    file.write_text(text)
    return file


# ── sequence ──────────────────────────────────────────────────────────────────

def test_each_arrow_runs_from_sender_to_receiver():
    rng = random.Random(3)
    for _ in range(200):
        names = ["a", "bob", "a much longer name", "db", "x"][:rng.randint(1, 5)]
        messages = [(rng.choice(names), rng.choice(names), "word " * rng.randint(0, 5))
                    for _ in range(rng.randint(1, 12))]
        x, width = columns(messages, 14)
        lines = [t.plain[2:] for t in draw(messages, x, 14)]
        assert max(map(len, lines)) <= width
        assert all(f"[{short_name(n, 14)}]" in lines[0] for n in x)
        body = iter(lines[1:-1])
        for a, b, text in messages:
            line = next(body)
            shown = text.strip() if len(text.strip()) <= 14 else text[:11]
            assert shown in line
            if a == b:
                assert line[x[a]:x[a] + 4] == "|--+"
                assert next(body)[x[a]:x[a] + 4] == "|<-+"
            elif x[a] < x[b]:
                assert line[x[a]:x[a] + 2] == "|-" and line[x[b] - 1:x[b] + 1] == ">|"
            else:
                assert line[x[b]:x[b] + 2] == "|<" and line[x[a] - 1:x[a] + 1] == "-|"
        assert next(body, None) is None


def test_sequence_order_and_limit(tmp_path):
    file = str(_csv(tmp_path, "at,source,target,m\n2,a,b,second\n1,b,a,first\n3,a,,lost\n"))
    out = run([file, "sequence", "--label", "m", "--by", "at"]).output
    assert out.index("first") < out.index("second") and "lost" not in out
    out = run([file, "sequence", "--label", "m", "--limit", "1"]).output
    assert "first" not in out and "First 1 of 2 messages" in out


# ── kanban ────────────────────────────────────────────────────────────────────

def test_board_runs_from_todo_to_done():
    assert board_order(["Done", "review", "blocked", "In Progress", "todo"]) == [
        "todo", "In Progress", "blocked", "review", "Done"]


def test_kanban_counts_what_it_leaves_out(tmp_path):
    file = _csv(tmp_path, "s,t\n" + "".join(f"todo,card{i}\n" for i in range(5)) + ",blank\n")
    out = run([str(file), "kanban", "s", "--label", "t", "--limit", "2"]).output
    assert "todo (5)" in out and "+3 more" in out and "(none) (1)" in out
    assert "card1" in out and "card2" not in out


# ── sankey ────────────────────────────────────────────────────────────────────

def test_bands_join_their_nodes_without_overlap():
    rng = random.Random(5)
    for _ in range(150):
        n = rng.randint(2, 12)
        pairs = {(rng.randrange(n), rng.randrange(n)) for _ in range(rng.randint(1, 20))}
        keys = [(0, f"n{i}") for i in range(n)]
        links = [(keys[a], keys[b], rng.choice([1, 5, 40, 300])) for a, b in sorted(pairs)]
        forward = set(_break_loops(keys, [k[:2] for k in links])[0])
        links = [k for k in links if k[:2] in forward]
        if not links:
            continue
        layers, bands = build(links)
        height = arrange(layers, bands, 24)
        for layer in layers:
            rows = [r for node in layer for r in range(node.top, node.top + node.rows)]
            assert len(rows) == len(set(rows)) and min(rows) >= 0 and max(rows) < height
        leaving, arriving = defaultdict(list), defaultdict(list)
        for b in bands:
            assert b.rows >= 1 and b.b.layer == b.a.layer + 1
            leaving[b.a] += range(b.start, b.start + b.rows)
            arriving[b.b] += range(b.end, b.end + b.rows)
            covered = path(b, lead=5, width=12)
            assert covered[0] == range(b.start, b.start + b.rows)
            assert set(covered[-1]) == set(range(b.end, b.end + b.rows))
            assert all(set(range(p.start - 1, p.stop + 1)) & set(q)
                       for p, q in pairwise(covered))
        for side in (leaving, arriving):
            for node, rows in side.items():
                assert len(rows) == len(set(rows))
                assert set(rows) <= set(range(node.top, node.top + node.rows))


def test_stages_add_up_when_small_names_are_merged(tmp_path):
    ds = make_datasource(_csv(tmp_path, "a,b,v\nx,p,10\nx,q,5\ny,r,1\ny,s,2\ny,p,-4\n,p,3\n"))
    flow = staged_flow(ds, ["a", "b"], "v", limit=2)
    assert sum(v for _, _, v in flow.links) == 21
    assert {b[1] for _, b, _ in flow.links} == {"p", "q", OTHER}
    assert {a[1] for a, _, _ in flow.links} == {"x", "(none)", OTHER}
    assert flow.skipped == 1


def test_linked_flow_sums_repeats_and_keeps_the_largest(tmp_path):
    ds = make_datasource(_csv(tmp_path, "s,t,v\na,b,1\na,b,2\nb,c,9\nc,d,1\n"))
    flow = linked_flow(ds, "s", "t", "v", limit=2)
    assert flow.links == [((0, "b"), (0, "c"), 9), ((0, "a"), (0, "b"), 3)]
    assert flow.total_links == 3


def test_sankey_lists_loops(tmp_path):
    out = run([str(_csv(tmp_path, "source,target\na,b\nb,a\nc,c\n")), "sankey"]).output
    assert "loops back" in out and "c → c  1" in out


# ── treemap ───────────────────────────────────────────────────────────────────

def test_tiles_cover_the_area_in_proportion():
    rng = random.Random(11)
    for _ in range(200):
        values = sorted((rng.choice([1, 7, 30, 200]) for _ in range(rng.randint(1, 25))),
                        reverse=True)
        w, h = rng.randint(20, 120), rng.randint(8, 40)
        rects = tile(values, (3, 5, 3 + h, 5 + w))
        covered = [(r, c) for t, le, b, ri in rects for r in range(t, b) for c in range(le, ri)]
        assert len(covered) == len(set(covered)) == w * h
        assert min(covered) == (3, 5) and max(covered) == (2 + h, 4 + w)
        for v, (t, le, b, ri) in zip(values, rects, strict=True):
            # Lines fall on whole characters, so each side can be off by one.
            true = v / sum(values) * w * h
            assert abs((b - t) * (ri - le) - true) <= (b - t) + (ri - le) + 1


def test_every_part_is_named_in_the_drawing_or_below_it():
    groups = [("big", 100.0, [("one", 90.0), ("two", 9.0), ("tiny", 1.0)]), ("small", 1.0, [])]
    lines, unnamed = draw_tiles(groups, 60, 16)
    text = "\n".join(line.plain for line in lines)
    left = {n for n, _ in unnamed}
    for name, full in (("big", "big"), ("one", "big / one"), ("two", "big / two"),
                       ("tiny", "big / tiny"), ("small", "small")):
        assert (name in text) != (full in left)
    assert "one" in text and "small" in left


def test_parts_add_up(tmp_path):
    ds = make_datasource(_csv(tmp_path, "a,b,v\nx,p,10\nx,q,5\ny,p,1\nz,p,2\nz,p,-3\nz,q,\n"))
    rows, skipped = parts(ds, ["a", "b"], "v", limit=2)
    assert rows == [("x", "p", 10), ("x", "q", 5), ("z", "p", 2), (OTHER, "p", 1)]
    assert skipped == 2


# ── radar ─────────────────────────────────────────────────────────────────────

def test_corners_stand_at_their_share_of_each_axis():
    values, ends = [10.0, 5.0, 0.0, 20.0], [10.0, 10.0, 10.0, 20.0]
    lines = [t.plain[2:] for t in draw_radar([("x", values)], ends, list("nesw"), 60, 21)]
    marks = {(r, c) for r, line in enumerate(lines) for c, ch in enumerate(line) if ch == "A"}
    assert marks == {(int(y // 4), int(x // 2)) for x, y in (
        corner(i, 4, v / e, 60, 21) for i, (v, e) in enumerate(zip(values, ends, strict=True)))}
    centre = corner(0, 4, 0, 60, 21)
    assert centre[1] - corner(0, 4, 1, 60, 21)[1] == corner(1, 4, 1, 60, 21)[0] - centre[0]


def test_radar_averages_and_refuses(tmp_path):
    file = str(_csv(tmp_path, "n,a,b,c\nx,1,2,3\nx,3,2,\ny,-1,0,0\n"))
    out = run([file, "radar", "n", "a", "b", "c", "--limit", "1"]).output
    assert "a 2" in out and "First 1 of 2" in out
    out = run([file, "radar", "n", "a", "b", "c", "--limit", "1", "--max", "10"]).output
    assert "a 10" in out and "c 10" in out
    with pytest.raises(DvError, match="negative"):
        runner.invoke(app, [file, "radar", "n", "a", "b", "c"], catch_exceptions=False)
    with pytest.raises(DvError, match="3 to 12"):
        runner.invoke(app, [file, "radar", "n", "a", "b"], catch_exceptions=False)


# ── gitgraph ──────────────────────────────────────────────────────────────────

LEFT, RIGHT, UP, DOWN = 1, 2, 4, 8


def _parents_reached(rows, start: int) -> set[str]:
    """Follow the lines down from the commit on row `start`, as a reader would."""
    found, todo = set(), [(start + 1, rows[start].lane)]
    while todo:
        r, lane = todo.pop()
        if r == len(rows):
            continue
        row = rows[r]
        if row.commit and row.lane == lane:
            found.add(row.commit.id)
            continue
        sides = row.cells.get(lane, 0)
        if not sides & UP:
            continue
        if sides & DOWN:
            todo.append((r + 1, lane))
        # A line only turns aside just below its commit, or where its lane ends.
        if r == start + 1 or not sides & DOWN:
            for step, out, back in ((-1, LEFT, RIGHT), (1, RIGHT, LEFT)):
                at = lane
                while sides & out:
                    gap = at if step > 0 else at - 1
                    if gap not in row.across:
                        break
                    at += step
                    there = row.cells.get(at, 0)
                    if there & back:            # else it passes under another lane
                        if there & DOWN:
                            todo.append((r + 1, at))
                        if not there & out:
                            break
    return found


def test_lines_lead_to_exactly_the_parents():
    rng = random.Random(9)
    for _ in range(300):
        n = rng.randint(1, 16)
        commits = [Commit(f"c{i}", [f"c{p}" for p in rng.sample(
            range(i + 1, n), min(n - i - 1, rng.choice([0, 1, 1, 1, 2, 3])))]) for i in range(n)]
        rows = git_layout(newest_first(commits))
        assert [r.commit.id for r in rows if r.commit] == [c.id for c in commits]
        for i, row in enumerate(rows):
            if row.commit:
                assert _parents_reached(rows, i) == set(row.commit.parents), commits


def test_commits_come_newest_first():
    old_first = [Commit("a", []), Commit("b", ["a"]), Commit("c", ["a"]), Commit("d", ["b", "c"])]
    assert [c.id for c in newest_first(old_first)] == ["d", "c", "b", "a"]
    with pytest.raises(DvError, match="own ancestors"):
        newest_first([Commit("a", ["b"]), Commit("b", ["a"])])


def test_gitgraph_says_what_is_left_out(tmp_path):
    file = str(_csv(tmp_path, "commit,parents\nc,b\nb,a\na,gone\n"))
    out = run([file, "gitgraph", "--limit", "2"]).output
    assert "2 newest of 3 commits" in out and "1 parents are not in the file" in out


# ── journey ───────────────────────────────────────────────────────────────────

def test_the_path_visits_every_score():
    rng = random.Random(2)
    for _ in range(100):
        steps = [(f"s{i // 3}", f"task {i}", float(rng.randint(1, 5)), "")
                 for i in range(rng.randint(1, 12))]
        lines = [t.plain for t in draw_journey(steps, 41)]
        lead = lines[0].index("1")
        before = None
        for _, task, score, _ in steps:
            line = next(x for x in lines if f"{task} " in x)
            at = lead + int(score - 1) * 10
            assert line[at] == "o"
            if before not in (None, at):
                assert line[before] == "+"
                assert set(line[min(before, at) + 1:max(before, at)]) == {"-"}
            before = at


def test_journey_scale_fits_the_scores():
    assert scale([2, 4]) == (1, 5)
    assert scale([0, 7]) == (0, 7)
    assert scale([-3, 2]) == (-3, 2)
    assert scale([0, 0]) == (0, 1)


# ── quadrant ──────────────────────────────────────────────────────────────────

def test_points_fall_in_their_zone_of_the_drawing():
    rng = random.Random(4)
    for _ in range(100):
        items = [(f"item{i}", rng.uniform(0, 10), rng.uniform(0, 10))
                 for i in range(rng.randint(1, 15))]
        lines = [t.plain for t in draw_quadrant(items, (5, 5), list("abcd"), 70, 21)]
        level = next(i for i, x in enumerate(lines[1:20], 1) if "+-" in x)
        middle = lines[0].index("+", lines[0].index("+") + 1)
        drawn = {zone((ch, c >= middle, r <= level), (1, 1))
                 for r, x in enumerate(lines[:21]) for c, ch in enumerate(x) if ch == "o"}
        assert drawn == {zone(i, (5, 5)) for i in items}
        text = "\n".join(lines)
        for name, *_ in items:              # a name is whole or absent, never overwritten
            if name != "item1":             # which is also in item10
                assert text.count(name) == text.count(f" {name} ") <= 1


def test_quadrant_splits_at_the_median_or_where_told(tmp_path):
    file = str(_csv(tmp_path, "n,x,y\na,1,1\nb,2,9\nc,9,2\nd,,5\n"))
    out = run([file, "quadrant", "x", "y", "--label", "n", "--zones", "A,B,C,D"]).output
    assert "Split at x 2 and y 2." in out
    assert "B (2)  b, c" in out and "C (1)  a" in out
    out = run([file, "quadrant", "x", "y", "--label", "n", "--split-x", "5"]).output
    assert "low x, high y (1)  b" in out
    with pytest.raises(DvError, match="four names"):
        runner.invoke(app, [file, "quadrant", "x", "y", "--label", "n", "--zones", "A"],
                      catch_exceptions=False)


# ── er ────────────────────────────────────────────────────────────────────────

DDL = """
CREATE TABLE users(id INTEGER PRIMARY KEY, name TEXT, boss INTEGER REFERENCES users(id));
CREATE TABLE places(country TEXT, city TEXT, PRIMARY KEY (country, city));
CREATE TABLE trips(id INTEGER PRIMARY KEY, who INTEGER REFERENCES users(id),
                   country TEXT, city TEXT,
                   FOREIGN KEY (country, city) REFERENCES places(country, city));
CREATE TABLE notes(txt TEXT);
"""


@pytest.fixture(params=["sqlite", "duckdb"])
def database(request, tmp_path):
    file = tmp_path / f"d.{request.param}"
    conn = (sqlite3 if request.param == "sqlite" else duckdb).connect(str(file))
    for statement in DDL.split(";"):
        if statement.strip():
            conn.execute(statement)
    conn.close()
    return file


def test_foreign_keys_are_read(database):
    schema = load_schema(make_datasource(database))
    assert [c for c, _ in schema.tables["trips"].columns] == ["id", "who", "country", "city"]
    assert schema.tables["places"].primary == ["country", "city"]
    found = {(k.table, *k.columns, k.parent, *k.parent_columns) for k in schema.keys}
    assert found == {("users", "boss", "users", "id"), ("trips", "who", "users", "id"),
                     ("trips", "country", "city", "places", "country", "city")}


def test_er_draws_tables_and_says_what_it_cannot(database):
    out = run([str(database), "er"]).output
    assert "[trips" in out and "trips.country, city → places.country, city" in out
    assert "users.boss → users.id  (loops back, so not drawn)" in out
    assert "notes  txt" in out
    out = run(["--table", "places", str(database), "er"]).output
    assert "[trips" in out and "[users" not in out


def test_sqlite_keys_with_loose_spelling(tmp_path):
    """SQLite lets a key omit the column, change case, or name no table at all."""
    file = tmp_path / "d.db"
    conn = sqlite3.connect(file)
    conn.execute("CREATE TABLE Users(uid INTEGER PRIMARY KEY)")
    conn.execute("CREATE TABLE a(u INTEGER REFERENCES users, g INTEGER REFERENCES gone(id))")
    conn.close()
    keys = load_schema(make_datasource(file)).keys
    assert [(k.columns, k.parent, k.parent_columns) for k in keys] == [
        (["u"], "Users", ["uid"]), (["g"], "gone", ["id"])]
    assert "(missing)" in run([str(file), "er"]).output


def test_er_refuses_what_it_cannot_do(database, tmp_path):
    with pytest.raises(DvError, match="is csv"):
        load_schema(make_datasource(_csv(tmp_path, "a\n1\n")))
    with pytest.raises(DvError, match="--where"):
        load_schema(make_datasource(database, where="id = 1"))
    ds = make_datasource(database, table="trip")
    with pytest.raises(DvError, match="No table 'trip'") as e:
        key_graph(ds, load_schema(ds), 1, 20)
    assert "trips" in e.value.hint


# ── city ──────────────────────────────────────────────────────────────────────

def test_buildings_are_as_tall_as_their_amounts():
    """The first line with a dot is the roof of the only building that is not on the ground."""
    set_charset(True)

    def roof(amount):
        # The tallest stands at the front, so the back one is measured beside it.
        lines = draw_city(["a"], ["x", "y", "z"], {("a", "z"): 100.0, ("a", "x"): amount}, 90, 40)
        left = [line.plain[:30].strip("\u2800 ") for line in lines]
        return next(r for r, part in enumerate(left) if part)
    heights = [roof(v) for v in (1, 25, 50, 75, 100)]
    steps = [a - b for a, b in pairwise(heights)]
    assert min(steps) > 0 and max(steps) - min(steps) <= 2, heights


def test_every_name_is_shown_and_nothing_leaves_the_canvas():
    set_charset(True)
    rng = random.Random(5)
    for _ in range(150):
        w, h = rng.randint(50, 160), rng.randint(10, 50)
        rows = [f"row{i}" for i in range(rng.randint(1, 9))]
        cols = [f"col{i}" for i in range(rng.randint(1, 9))]
        if len(rows) + len(cols) > room_for(rows, cols, w, h):
            continue
        amounts = {(r, c): rng.choice([0, -5, 1, 40, 900]) for r in rows for c in cols}
        lines = draw_city(rows, cols, amounts, w, h)
        text = "\n".join(line.plain for line in lines)
        assert len(lines) == h and max(line.cell_len for line in lines) <= w
        assert all(name in text for name in rows + cols), text


def test_a_nearer_building_hides_the_one_behind():
    set_charset(True)
    tall = {("b", "y"): 100.0}              # stands right in front of a, x
    assert ([t.plain for t in draw_city(["a", "b"], ["x", "y"], tall | {("a", "x"): 40.0}, 60, 30)]
            == [t.plain for t in draw_city(["a", "b"], ["x", "y"], tall, 60, 30)])
    beside = draw_city(["a", "b"], ["x", "y"], tall | {("a", "y"): 40.0}, 60, 30)
    assert beside != draw_city(["a", "b"], ["x", "y"], tall, 60, 30)


def test_city_adds_up_months_and_says_what_it_leaves_out(tmp_path):
    lines = ["shop,when,sold"]
    lines += [f"s{i},2026-{m:02}-0{d},{i + 1}" for i in range(30) for m in (11, 12) for d in (1, 2)]
    lines += ["s3,2026-11-05,-1000", "s4,,7"]
    file = _csv(tmp_path, "\n".join(lines) + "\n")
    out = run([str(file), "city", "shop", "when", "--sum", "sold"]).output
    assert "s29 · 2026-11  60" in out and "2026-12" in out and "(none)" in out
    assert "No room for the smallest" in out and "s0" in out.split("smallest")[1]
    assert "above zero" in run([str(_csv(tmp_path, "a,b,n\nx,y,-1\n")), "city", "a", "b",
                                "--sum", "n"]).output

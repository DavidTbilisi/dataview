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
from dv.core.flow import OTHER, linked_flow, staged_flow
from dv.render.graph import _break_loops, short_name
from dv.render.kanban import board_order
from dv.render.sankey import arrange, build, path
from dv.render.sequence import columns, draw
from tests.test_cli import run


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
    assert "loops back" in out and "c -> c  1" in out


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
    assert "[trips" in out and "trips.country, city -> places.country, city" in out
    assert "users.boss -> users.id  (loops back, so not drawn)" in out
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

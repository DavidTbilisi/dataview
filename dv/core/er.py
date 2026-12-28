"""Tables of a SQLite or DuckDB file, and the foreign keys between them."""

import difflib
import sqlite3
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass, field

import duckdb

from dv.core.datasource import DataSource
from dv.core.errors import DvError
from dv.core.graph import Graph, load_graph
from dv.core.sql import ident


@dataclass
class Table:
    name: str
    columns: list[tuple[str, str]] = field(default_factory=list)    # name, type
    primary: list[str] = field(default_factory=list)


@dataclass
class ForeignKey:
    table: str
    columns: list[str]
    parent: str
    parent_columns: list[str]


@dataclass
class Schema:
    tables: dict[str, Table]
    keys: list[ForeignKey]


def load_schema(ds: DataSource) -> Schema:
    if ds.format not in ("sqlite", "duckdb"):
        raise DvError(f"er draws the tables of a database, and {ds.path.name} is {ds.format}",
                      hint="Give it a SQLite or DuckDB file; for links between rows use graph.")
    if ds.where:
        raise DvError("--where filters rows, and er draws tables",
                      hint="Use --table <name> to draw only what surrounds one table.")
    schema = _sqlite(ds) if ds.format == "sqlite" else _duckdb(ds)
    if not schema.tables:
        raise DvError(f"No tables found in {ds.path.name}")
    return schema


def _sqlite(ds: DataSource) -> Schema:
    # DuckDB's SQLite reader does not report foreign keys, so ask SQLite itself.
    tables, found = {}, []
    with closing(sqlite3.connect(f"{ds.paths[0].resolve().as_uri()}?mode=ro", uri=True)) as conn:
        try:
            names = [n for (n,) in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\' ORDER BY name")]
        except sqlite3.DatabaseError as e:
            raise DvError(f"Could not read {ds.path.name}", hint=str(e)) from e
        for name in names:
            info = conn.execute(f"PRAGMA table_info({ident(name)})").fetchall()
            tables[name] = Table(name, [(c[1], c[2].lower()) for c in info],
                                 [c[1] for c in sorted(info, key=lambda c: c[5]) if c[5]])
            keys = defaultdict(list)
            for k in conn.execute(f"PRAGMA foreign_key_list({ident(name)})").fetchall():
                keys[k[0]].append(k)
            # SQLite numbers a table's keys from the last one written.
            found += [(name, sorted(keys[i], key=lambda k: k[1]))
                      for i in sorted(keys, reverse=True)]
    spelled = {n.lower(): n for n in tables}
    links = []
    for name, parts in found:
        parent = spelled.get(parts[0][2].lower(), parts[0][2])
        target = [k[4] for k in parts]
        if None in target:      # REFERENCES parent, with no column: its primary key
            target = tables[parent].primary if parent in tables else []
        links.append(ForeignKey(name, [k[3] for k in parts], parent, target))
    return Schema(tables, links)


def _duckdb(ds: DataSource) -> Schema:
    with duckdb.connect(str(ds.paths[0]), read_only=True) as conn:
        here = "database_name = current_database() AND schema_name = 'main'"
        tables = {n: Table(n) for (n,) in conn.execute(
            f"SELECT table_name FROM duckdb_tables() WHERE {here} ORDER BY 1").fetchall()}
        for t, c, kind in conn.execute(
                f"SELECT table_name, column_name, data_type FROM duckdb_columns() "
                f"WHERE {here} ORDER BY table_name, column_index").fetchall():
            if t in tables:         # views have columns too
                tables[t].columns.append((c, kind.lower()))
        links = []
        for t, kind, cols, parent, target in conn.execute(
                f"SELECT table_name, constraint_type, constraint_column_names, referenced_table, "
                f"referenced_column_names FROM duckdb_constraints() WHERE {here} "
                f"ORDER BY table_name, constraint_index").fetchall():
            if kind == "PRIMARY KEY":
                tables[t].primary = cols
            elif kind == "FOREIGN KEY":
                links.append(ForeignKey(t, cols, parent, target))
    return Schema(tables, links)


def key_graph(ds: DataSource, schema: Schema, depth: int, limit: int) -> Graph:
    """The tables to draw: those most linked, or those around --table."""
    focus = ds.source_table
    names = list(schema.tables)
    if focus is not None and focus not in names:
        close = difflib.get_close_matches(focus, names, n=1, cutoff=0.6)
        raise DvError(f"No table {focus!r} in {ds.path.name}", hint=(
            f"Did you mean {close[0]!r}?" if close else f"Available: {', '.join(names)}"))
    linked = {t for k in schema.keys for t in (k.table, k.parent)}
    if not linked or (focus is not None and focus not in linked):
        return Graph([focus] if focus else [], [], len(linked), 0, focus)
    links = DataSource(ds.path, ds.format)
    links.connection = duckdb.connect()
    links.connection.execute("CREATE TABLE data(source VARCHAR, target VARCHAR)")
    links.connection.executemany("INSERT INTO data VALUES (?, ?)",
                                 [(k.table, k.parent) for k in schema.keys])
    try:
        return load_graph(links, "source", "target", limit, focus, depth)
    finally:
        links.close()

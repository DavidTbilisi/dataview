"""Nodes and links read from a table with one row per link."""

import difflib
from dataclasses import dataclass

from dv.core.datasource import DataSource
from dv.core.errors import DvError
from dv.core.query import get_connection
from dv.core.sql import ident


@dataclass
class Graph:
    nodes: list[str]                        # in order of first appearance
    links: list[tuple[str, str, int]]       # source, target, rows; same order
    total_nodes: int
    total_links: int
    focus: str | None = None


def load_graph(ds: DataSource, source: str, target: str, limit: int,
               node: str | None = None, depth: int = 1) -> Graph:
    """The `limit` most connected nodes, or those within `depth` links of `node`.

    Rows repeating a link are counted in SQL, so what reaches Python is bounded
    by the number of nodes drawn rather than the size of the file.
    """
    conn = get_connection(ds)
    s, t = ident(source), ident(target)
    conn.execute(
        f"CREATE OR REPLACE TEMP TABLE _dv_links AS "
        f"SELECT {s}::VARCHAR AS a, {t}::VARCHAR AS b, count(*) AS n, min(rowid) AS pos "
        f"FROM {ident(ds.table_name)} WHERE {s} IS NOT NULL AND {t} IS NOT NULL GROUP BY 1, 2"
    )
    conn.execute(
        "CREATE OR REPLACE TEMP TABLE _dv_nodes AS SELECT name, count(*) AS degree FROM "
        "(SELECT a AS name FROM _dv_links UNION ALL SELECT b FROM _dv_links) GROUP BY name"
    )
    total_nodes = conn.execute("SELECT count(*) FROM _dv_nodes").fetchone()[0]
    total_links = conn.execute("SELECT count(*) FROM _dv_links").fetchone()[0]

    limit = max(1, limit)
    if node is None:
        keep = [r[0] for r in conn.execute(
            "SELECT name FROM _dv_nodes ORDER BY degree DESC, name LIMIT ?", [limit]).fetchall()]
    else:
        keep = _neighbourhood(conn, node, depth, limit)

    links = conn.execute(
        "SELECT a, b, n FROM _dv_links WHERE a IN (SELECT unnest(?)) "
        "AND b IN (SELECT unnest(?)) ORDER BY pos, a, b", [keep, keep]).fetchall()
    # A node whose every link leads to one left out has nothing to be drawn to.
    nodes = list(dict.fromkeys(name for a, b, _ in links for name in (a, b)))
    return Graph(nodes, links, total_nodes, total_links, node)


def _neighbourhood(conn, node: str, depth: int, limit: int) -> list[str]:
    """`node`, then the nodes around it, nearest and most connected first."""
    if not conn.execute("SELECT 1 FROM _dv_nodes WHERE name = ?", [node]).fetchone():
        names = [r[0] for r in conn.execute(
            "SELECT name FROM _dv_nodes ORDER BY degree DESC, name LIMIT 5000").fetchall()]
        close = difflib.get_close_matches(node, names, n=1, cutoff=0.5)
        raise DvError(f"No node {node!r}", hint=(
            f"Did you mean {close[0]!r}?" if close else f"Most connected: {', '.join(names[:5])}"))
    keep = [node]
    frontier = [node]
    for _ in range(max(0, depth)):
        if len(keep) >= limit:
            break
        frontier = [r[0] for r in conn.execute(
            "SELECT name FROM _dv_nodes WHERE name NOT IN (SELECT unnest(?)) AND name IN ("
            "  SELECT b FROM _dv_links WHERE a IN (SELECT unnest(?))"
            "  UNION SELECT a FROM _dv_links WHERE b IN (SELECT unnest(?))"
            ") ORDER BY degree DESC, name LIMIT ?",
            [keep, frontier, frontier, limit - len(keep)]).fetchall()]
        if not frontier:
            break
        keep += frontier
    return keep

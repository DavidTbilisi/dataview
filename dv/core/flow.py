"""Amounts flowing between nodes or split by columns, for sankey and treemap."""

from dataclasses import dataclass

from dv.core.datasource import DataSource
from dv.core.query import get_connection
from dv.core.sql import ident

OTHER = "(other)"
Key = tuple[int, str]       # (stage, name); the stage is 0 throughout for linked rows


@dataclass
class Flow:
    links: list[tuple[Key, Key, float]]     # largest first
    total_links: int                        # before any were left out
    skipped: int                            # rows whose amount is negative or blank


def _amount(value: str | None) -> str:
    return f"{ident(value)}::DOUBLE" if value else "1::DOUBLE"


def linked_flow(ds: DataSource, source: str, target: str, value: str | None, limit: int) -> Flow:
    """The `limit` largest flows, from one row per flow."""
    conn = get_connection(ds)
    s, t = ident(source), ident(target)
    rows = conn.execute(f"""
        SELECT {s}::VARCHAR, {t}::VARCHAR, sum({_amount(value)}) AS v, count(*) OVER ()
        FROM data WHERE {s} IS NOT NULL AND {t} IS NOT NULL AND {_amount(value)} > 0
        GROUP BY 1, 2 ORDER BY v DESC, 1, 2 LIMIT ?""", [max(1, limit)]).fetchall()
    return Flow([((0, a), (0, b), v) for a, b, v, _ in rows],
                rows[0][3] if rows else 0, _skipped(conn, value))


def staged_flow(ds: DataSource, stages: list[str], value: str | None, limit: int) -> Flow:
    """How the rows split at each column in turn.

    Each column keeps its `limit` largest names; the rest become "(other)", so
    every stage still adds up to the whole.
    """
    conn = _split(ds, stages, value, limit)
    links = []
    for i in range(len(stages) - 1):
        links += [((i, a), (i + 1, b), n) for a, b, n in conn.execute(
            f"SELECT s{i}, s{i + 1}, sum(v) AS n FROM _dv_stages "
            f"GROUP BY 1, 2 ORDER BY n DESC, 1, 2").fetchall()]
    return Flow(links, len(links), _skipped(conn, value))


def parts(ds: DataSource, levels: list[str], value: str | None,
          limit: int) -> tuple[list[tuple], int]:
    """(name at each level..., amount), largest first, and the rows left out."""
    conn = _split(ds, levels, value, limit)
    names = ", ".join(f"s{i}" for i in range(len(levels)))
    rows = conn.execute(f"SELECT {names}, sum(v) AS n FROM _dv_stages "
                        f"GROUP BY {names} ORDER BY n DESC, {names}").fetchall()
    return rows, _skipped(conn, value)


def _split(ds: DataSource, stages: list[str], value: str | None, limit: int):
    """Put the rows in `_dv_stages`, with each column's smaller names merged."""
    conn = get_connection(ds)
    v = _amount(value)
    picked = []
    for i, col in enumerate(stages):
        name = f"coalesce({ident(col)}::VARCHAR, '(none)')"
        picked.append(
            f"CASE WHEN {name} IN (SELECT {name} FROM data WHERE {v} > 0 GROUP BY 1 "
            f"ORDER BY sum({v}) DESC, 1 LIMIT {max(1, limit)}) "
            f"THEN {name} ELSE '{OTHER}' END AS s{i}")
    conn.execute(f"CREATE OR REPLACE TEMP TABLE _dv_stages AS "
                 f"SELECT {', '.join(picked)}, {v} AS v FROM data WHERE {v} > 0")
    return conn


def _skipped(conn, value: str | None) -> int:
    if value is None:
        return 0
    return conn.execute(f"SELECT count(*) FROM data WHERE {_amount(value)} < 0 "
                        f"OR {_amount(value)} IS NULL").fetchone()[0]

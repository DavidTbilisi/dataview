"""Two files compared row by row on a key column.

Both are tables on one connection, so the comparison is a join and only the
rows that differ are brought into Python. Holding every row of both files as a
dict took 900MB and 14 seconds for 600,000 rows against themselves.
"""

from dataclasses import dataclass

from dv.core.datasource import DataSource
from dv.core.query import get_connection, run_query
from dv.core.sql import ident, kind_of

# What the second file is loaded as, beside the first one's `data`.
OTHER = "_dv_other"

_KEY = "_dv_key"


@dataclass
class Diff:
    key: str
    columns: list[str]              # in both files, as the first spells and orders them
    columns_added: list[str]        # only in the second
    columns_removed: list[str]      # only in the first
    added: list[dict]               # rows whose key only the second file has
    removed: list[dict]
    changed: list[tuple[str, list[tuple[str, object, object]]]]   # key: (column, before, after)
    repeats: tuple[int, int]        # rows in each file whose key a later row has too


def _types(ds: DataSource) -> dict[str, str]:
    """Column name to DuckDB type, in the file's order."""
    return dict(get_connection(ds).execute(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_name = ? ORDER BY ordinal_position", [ds.table_name]).fetchall())


def _keyed(ds: DataSource, key: str) -> str:
    """The table with one row per key - the last, as the file reads - and the key as text.

    As text because the two files may type it differently: 7 in one is '7' in
    the other when a single stray value turned its column into text.
    """
    k = f"{ident(key)}::VARCHAR"
    return (f"(SELECT *, {k} AS {_KEY} FROM {ident(ds.table_name)} WHERE {ident(key)} IS NOT NULL "
            f"QUALIFY row_number() OVER (PARTITION BY {k} ORDER BY rowid DESC) = 1)")


def _repeats(ds: DataSource, key: str) -> int:
    k = ident(key)
    return run_query(ds, f"SELECT count({k}) - count(DISTINCT {k}::VARCHAR) AS n "
                         f"FROM {ident(ds.table_name)}").rows[0]["n"]


def compare(first: DataSource, second: DataSource, key: str) -> Diff:
    """What `second` adds to, removes from and changes in `first`, matching rows on `key`.

    `second` must already be loaded beside `first`: `get_connection(second, beside=first)`.
    """
    conn = get_connection(first)
    ours, theirs = _types(first), _types(second)
    # The two files may spell a column in different case; everything is reported under ours.
    spelt = {name.lower(): name for name in ours}
    found = {name.lower(): name for name in theirs}
    shared = [name for name in ours if name.lower() in found]
    a, b = _keyed(first, key), _keyed(second, found[key.lower()])
    on = f"ON a.{_KEY} = b.{_KEY}"

    def rows(sql: str) -> list[dict]:
        result = conn.execute(sql)
        names = [d[0] for d in result.description]
        return [dict(zip(names, row, strict=True)) for row in result.fetchall()]

    removed = rows(f"SELECT {', '.join(f'a.{ident(c)}' for c in ours)} "
                   f"FROM {a} a ANTI JOIN {b} b {on} ORDER BY a.{_KEY}")
    added = rows(
        "SELECT " + ", ".join(f"b.{ident(c)} AS {ident(spelt.get(c.lower(), c))}" for c in theirs)
        + f" FROM {b} b ANTI JOIN {a} a {on} ORDER BY b.{_KEY}")

    compared = [c for c in shared if c != key]
    pairs, differs = [], []
    for c in compared:
        mine, yours = f"a.{ident(c)}", f"b.{ident(found[c.lower()])}"
        # 5 and 5.0 are one number, but '5' and '5.0' are two pieces of text: a
        # column is compared as numbers only where both files read it as numbers.
        kinds = kind_of(ours[c]), kind_of(theirs[found[c.lower()]])
        numbers = all(kind in ("integer", "float") for kind in kinds)
        differs.append(f"{mine} IS DISTINCT FROM {yours}" if numbers else
                       f"{mine}::VARCHAR IS DISTINCT FROM {yours}::VARCHAR")
        pairs.append(f"{mine}, {yours}, {differs[-1]}")
    changed = []
    if compared:
        for k, *cells in conn.execute(
                f"SELECT a.{_KEY}, {', '.join(pairs)} FROM {a} a JOIN {b} b {on} "
                f"WHERE {' OR '.join(differs)} ORDER BY a.{_KEY}").fetchall():
            changed.append((k, [(c, cells[i * 3], cells[i * 3 + 1])
                                for i, c in enumerate(compared) if cells[i * 3 + 2]]))

    return Diff(
        key=key, columns=shared,
        columns_added=[name for name in theirs if name.lower() not in spelt],
        columns_removed=[name for name in ours if name.lower() not in found],
        added=added, removed=removed, changed=changed,
        repeats=(_repeats(first, key), _repeats(second, found[key.lower()])),
    )

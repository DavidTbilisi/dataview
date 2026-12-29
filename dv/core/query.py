import difflib

import duckdb

from dv.core.datasource import DataSource, ResultView
from dv.core.errors import DvError
from dv.core.sql import ident, kind_of, lit, order_by_row, quote_path
from dv.render.theme import warn

# Names tried for the column naming each row's source file, in order. The
# first that does not collide with a column already in the data wins.
_FILENAME_COLS = ("filename", "_filename")


def _paths_literal(ds: DataSource) -> str:
    """One quoted path, or a SQL list of them for a multi-file input."""
    paths = ds.paths
    if len(paths) == 1:
        return quote_path(paths[0])
    return "[" + ", ".join(quote_path(p) for p in paths) + "]"


def _decimal_mark(ds: DataSource) -> str | None:
    """The mark --decimal named, for the formats that write their numbers as text."""
    return ds.decimal if ds.format in ("csv", "tsv") else None


def _get_read_expr(ds: DataSource, filename_col: str | None = None) -> str:
    p = _paths_literal(ds)
    fmt = ds.format

    opts = ""
    if ds.multi:
        # Without union_by_name a column missing from the first file is
        # silently dropped from all of them, which loses data without a word.
        opts = ", union_by_name=true"
        if filename_col:
            opts += f", filename={lit(filename_col)}"

    if _decimal_mark(ds):
        opts += f", decimal_separator={lit(ds.decimal)}"

    if fmt == "csv":
        return f"read_csv_auto({p}{opts})"
    elif fmt == "tsv":
        return f"read_csv_auto({p}, delim='\\t'{opts})"
    elif fmt == "json":
        return f"read_json_auto({p}{opts})"
    elif fmt == "ndjson":
        return f"read_ndjson_auto({p}{opts})"
    elif fmt == "parquet":
        return f"read_parquet({p}{opts})"
    elif fmt in ("sqlite", "duckdb"):
        raise ValueError(f"Use attach for {fmt} files")
    else:
        raise ValueError(f"Cannot generate read expression for format: {fmt}")


def _multi_file_select(conn: duckdb.DuckDBPyConnection, ds: DataSource) -> str:
    """A SELECT over every input file, tagged with which file each row came from.

    "which file did this come from" is the first question a multi-file input
    raises, so the column is always there. DuckDB gives the full path; only the
    basename is worth showing, and REPLACE swaps it in place.
    """
    for col in _FILENAME_COLS:
        expr = _get_read_expr(ds, filename_col=col)
        try:
            # Binds the reader without reading any rows, so a name that
            # collides with a column in the data is rejected here.
            conn.execute(f"SELECT * FROM {expr} LIMIT 0")
        except duckdb.Error:
            continue
        c = ident(col)
        return f"SELECT * REPLACE (parse_filename({c}) AS {c}) FROM {expr}"
    # Both names are taken by real columns: read the files without the tag
    # rather than refusing to read them at all.
    return f"SELECT * FROM {_get_read_expr(ds)}"


def _read_grouped_numbers(conn: duckdb.DuckDBPyConnection, select: str, mark: str) -> str:
    """Read `select` into a table whose grouped numbers are numbers, and return a SELECT of it.

    1.234,56 is text to DuckDB even once it knows the comma is the decimal mark.
    Its own `thousands` option reads it, but drops the dots from every column, so
    that 10.0.0.1 becomes 10001. Here a column is converted only if every value
    in it is grouped strictly in threes, which an address or a version is not.

    The whole column has to be seen to know that, so the file is read in full
    even for `head`.
    """
    group = "." if mark == "," else ","
    number = rf"-?(\d{{1,3}}(\{group}\d{{3}})+|\d+)(\{mark}\d+)?"
    conn.execute(f"CREATE TEMP TABLE _read AS {select}")
    text = [ident(name) for name, kind, *_ in conn.execute("DESCRIBE _read").fetchall()
            if kind == "VARCHAR"]
    if text:
        # At least one value has to be grouped: a column of plain digits that
        # DuckDB chose to keep as text is not this function's to change.
        grouped = conn.execute(
            "SELECT " + ", ".join(
                f"bool_and(regexp_full_match({c}, ?)) AND bool_or(contains({c}, ?))" for c in text
            ) + " FROM _read",
            [number, group] * len(text),
        ).fetchone()
        for c, yes in zip(text, grouped, strict=True):
            if yes:
                conn.execute(
                    f"ALTER TABLE _read ALTER {c} TYPE DOUBLE USING "
                    f"replace(replace({c}, {lit(group)}, ''), {lit(mark)}, '.')::DOUBLE"
                )
    return "SELECT * FROM _read"


def get_connection(ds: DataSource, beside: DataSource | None = None,
                   ) -> duckdb.DuckDBPyConnection:
    """Return the cached connection for this source, creating it on first use.

    `beside` loads it into another source's connection instead of one of its
    own, under its own `table_name`, so that the two can be joined: see
    dv/core/diff.py.

    The source is materialized into a real table rather than a view, so the
    input file is parsed once per process instead of once per query - which is
    what most commands want, since they run several queries over it.

    Commands that read once and bounded set `ds.stream` instead and get a view,
    so DuckDB pushes their LIMIT into the scan rather than parsing every row to
    show a handful. On a 91MB CSV that is the difference between 0.29s and
    0.04s for `head`.
    """
    if ds.connection is not None:
        return ds.connection

    conn = get_connection(beside) if beside is not None else duckdb.connect()

    if ds.format in ("sqlite", "duckdb"):
        _attach_database(conn, ds, alone=beside is None)
    else:
        select = (_multi_file_select(conn, ds) if ds.multi
                  else f"SELECT * FROM {_get_read_expr(ds)}")
        mark = _decimal_mark(ds)
        if mark:
            select = _read_grouped_numbers(conn, select, mark)
        _load(conn, ds, select)
        if mark and not ds.stream:
            # shortcut: the file is held twice while `data` is copied from this, so that
            # --where filters the numbers; filter in place if such files get large.
            conn.execute("DROP TABLE _read")
        _warn_if_unsplit(conn, ds)

    ds.connection = conn
    return conn


def _load(conn: duckdb.DuckDBPyConnection, ds: DataSource, select: str) -> None:
    """Register `select` as `data`, applying a global --where.

    Filtering here rather than in each command means every one of them - charts
    and reports included - honours --where without knowing it exists, and only
    the matching rows are ever materialized.
    """
    kind = "VIEW" if ds.stream else "TABLE"
    sql = f"CREATE {kind} {ident(ds.table_name)} AS {select}"
    if ds.where:
        sql += f" WHERE {ds.where}"
    try:
        conn.execute(sql)
    except duckdb.Error as e:
        if not ds.where:
            raise
        raise DvError(
            f"Could not apply --where {ds.where!r}",
            hint=str(e).strip().splitlines()[0],
        ) from e


def _attach_database(conn: duckdb.DuckDBPyConnection, ds: DataSource, alone: bool = True) -> None:
    """Attach a SQLite/DuckDB file and expose its tables on the connection.

    Every table is registered as a view under its own name, so `query` can join
    across them. One of them also becomes `data` for the single-table commands:
    the one named by --table, or the only table if the file has just one.

    A database loaded beside another (`alone=False`) is attached under a name
    of its own and brings only its one table: `src` and the views are the
    first's, and its tables may well be called the same.
    """
    src = "src" if alone else f"src{ds.table_name}"
    # paths[0], not path: a glob matching one database expands to the real file.
    conn.execute(f"ATTACH {quote_path(ds.paths[0])} AS {ident(src)} (READ_ONLY)")
    # An attached database is a *catalog* named 'src'; its tables live in the
    # 'main' schema inside it. Filtering on table_schema found nothing, which
    # made every SQLite and DuckDB file look empty.
    names = [
        r[0]
        for r in conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_catalog = ? ORDER BY table_name", [src]
        ).fetchall()
    ]
    if not names:
        raise DvError(f"No tables found in {ds.path.name}")

    for name in names:
        if alone and name != ds.table_name:
            conn.execute(f"CREATE VIEW {ident(name)} AS SELECT * FROM src.{ident(name)}")

    chosen = ds.source_table
    if chosen is None:
        if len(names) > 1:
            raise DvError(
                f"{ds.path.name} has {len(names)} tables; pick one with --table",
                hint=f"Available: {', '.join(names)}",
            )
        chosen = names[0]
    elif chosen not in names:
        close = difflib.get_close_matches(chosen, names, n=1, cutoff=0.6)
        raise DvError(
            f"No table {chosen!r} in {ds.path.name}",
            hint=(f"Did you mean {close[0]!r}?" if close
                  else f"Available: {', '.join(names)}"),
        )

    _load(conn, ds, f"SELECT * FROM {ident(src)}.{ident(chosen)}")


_DELIMITERS = (",", "\t", ";", "|")


def _warn_if_unsplit(conn: duckdb.DuckDBPyConnection, ds: DataSource) -> None:
    """Warn when a delimited file did not actually split into columns.

    Rows with inconsistent field counts make DuckDB's sniffer give up on the
    delimiter and read each line as one value, so the sole column ends up named
    after the whole header line. Loading still succeeds, and silently reporting
    "1 column" on a ragged file is more misleading than a warning.
    """
    if ds.format not in ("csv", "tsv"):
        return
    cols = [
        r[0]
        for r in conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = ?",
            [ds.table_name],
        ).fetchall()
    ]
    if len(cols) == 1 and any(d in cols[0] for d in _DELIMITERS):
        warn(
            f"{ds.path.name} did not split into columns - read as a single "
            f"column named {cols[0]!r}.",
            hint="Rows with differing field counts stop the delimiter being detected.",
        )


def _names(description) -> list[str]:
    """The result's column names, numbering any that repeat.

    A row is a dict keyed by these, so `select a.id, b.id` would otherwise keep
    one value and show it under both headings.
    """
    names: list[str] = []
    for name, *_ in description:
        new, n = name, 0
        while new in names:
            n += 1
            new = f"{name}_{n}"
        names.append(new)
    return names


def run_query(ds: DataSource, sql: str, params: list | None = None) -> ResultView:
    """Run SQL against the source. User values belong in `params`, not in `sql`."""
    conn = get_connection(ds)
    result = conn.execute(sql, params) if params else conn.execute(sql)
    columns = _names(result.description)
    rows = [dict(zip(columns, row, strict=True)) for row in result.fetchall()]
    return ResultView(columns=columns, rows=rows)


def run_query_capped(ds: DataSource, sql: str, limit: int) -> ResultView:
    """Run user SQL, materializing at most `limit` rows in Python.

    A bare `select * from data` over a large file used to build one dict per
    row before rendering any of them, which is unusable long before it is slow.
    Fetching limit+1 rows detects that there is more without reading it.
    """
    conn = get_connection(ds)
    result = conn.execute(sql)
    if result.description is None:      # a statement that returns no rows
        return ResultView(columns=[], rows=[])

    cols = _names(result.description)
    fetched = result.fetchmany(limit + 1)
    truncated = len(fetched) > limit
    rows = [dict(zip(cols, row, strict=True)) for row in fetched[:limit]]

    total = None
    if truncated:
        try:
            total = conn.execute(f"SELECT count(*) FROM ({sql}) AS _dv_count").fetchone()[0]
        except duckdb.Error:
            # Not every statement can be wrapped in a subquery; the row cap
            # still holds, we just cannot name the total.
            total = None

    return ResultView(
        columns=cols,
        rows=rows,
        metadata={"truncated": truncated, "total": total, "shown": len(rows)},
    )


def columns(ds: DataSource) -> list[str]:
    """Column names of the source table."""
    conn = get_connection(ds)
    return [
        r[0]
        for r in conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = ? ORDER BY ordinal_position",
            [ds.table_name],
        ).fetchall()
    ]


def require_columns(ds: DataSource, *names: str | None) -> list[str | None]:
    """Return the names as the file spells them, or raise a friendly DvError.

    SQL matches column names in any case but result rows are keyed by the
    file's spelling, so callers must carry on with the names returned here.
    """
    available = columns(ds)
    lowered = {c.lower(): c for c in available}
    resolved: list[str | None] = []
    for name in names:
        if name is None or name in available:
            resolved.append(name)
            continue
        if name.lower() in lowered:
            resolved.append(lowered[name.lower()])
            continue
        close = difflib.get_close_matches(name, available, n=1, cutoff=0.6)
        hint = f"Did you mean {close[0]!r}?" if close else f"Available: {', '.join(available)}"
        raise DvError(f"Unknown column {name!r}", hint=hint)
    return resolved


def require_numeric(ds: DataSource, *names: str | None) -> list[str | None]:
    """Like `require_columns`, but also rejects non-numeric columns."""
    resolved = require_columns(ds, *names)
    conn = get_connection(ds)
    types = dict(
        conn.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_name = ?",
            [ds.table_name],
        ).fetchall()
    )
    for name in resolved:
        if name is None:
            continue
        t = str(types.get(name, ""))
        # By kind, not by spelling: INTEGER[] and INTERVAL both have INT in them.
        if kind_of(t) not in ("integer", "float"):
            raise DvError(
                f"Column {name!r} is not numeric (type {t or 'unknown'})",
                hint="This command needs a numeric column.",
            )
    return resolved


def run_table_query(
    ds: DataSource,
    limit: int = 50,
    columns: list[str] | None = None,
    where: str | None = None,
    sort: str | None = None,
    desc: bool = False,
) -> ResultView:
    if columns:
        columns = require_columns(ds, *columns)
        col_expr = ", ".join(ident(c) for c in columns)
    else:
        col_expr = "*"
    if sort:
        [sort] = require_columns(ds, sort)
    sql = f"SELECT {col_expr} FROM {ident(ds.table_name)}"
    if where:
        sql += f" WHERE {where}"
    if sort:
        sql += " " + order_by_row(sort, desc)
    sql += f" LIMIT {int(limit)}"
    return run_query(ds, sql)

"""Chart and diagram commands."""


import typer

from dv.app import (
    app,
    chart_width,
    limit_or_default,
)
from dv.app import (
    ds as _ds,
)
from dv.core.er import key_graph, load_schema
from dv.core.errors import DvError
from dv.core.flow import linked_flow, parts, staged_flow
from dv.core.graph import load_graph
from dv.core.query import get_connection, require_columns, require_numeric, run_query
from dv.core.sql import ident, order_by_agg, order_by_row
from dv.core.stats import (
    box_stats,
    cross_counts,
    cross_totals,
    daily_totals,
    numeric_bins,
    scatter_grid,
    spark_series,
)
from dv.render.box import render_box
from dv.render.calendar import render_calendar
from dv.render.charts import render_bar, render_composition, render_scatter, render_sparkline
from dv.render.city import render_city
from dv.render.er import render_er
from dv.render.gantt import render_gantt
from dv.render.gitgraph import Commit, render_gitgraph
from dv.render.graph import render_graph
from dv.render.graph3d import render_graph3d
from dv.render.heatmap import render_heatmap
from dv.render.histogram import render_histogram
from dv.render.journey import render_journey
from dv.render.kanban import render_kanban
from dv.render.quadrant import render_quadrant
from dv.render.radar import render_radar
from dv.render.sankey import render_sankey
from dv.render.sequence import render_sequence
from dv.render.table import render_table
from dv.render.theme import charset, console
from dv.render.timeline import render_timeline
from dv.render.tree import render_tree
from dv.render.treemap import render_treemap


@app.command()
def bar(
    column: str = typer.Argument(..., help="Column to count or aggregate"),
    sum_col: str | None = typer.Option(None, "--sum", help="Column to sum"),
    avg_col: str | None = typer.Option(None, "--avg", help="Column to average"),
    limit: int | None = typer.Option(None, "--limit", "-l"),
    width: int | None = typer.Option(None, "--width"),
):
    """Show a bar chart (count, sum, or average) for a column."""
    ds = _ds()
    limit = limit_or_default(limit, 20)
    width = chart_width(width)
    column, sum_col, avg_col = require_columns(ds, column, sum_col, avg_col)
    if sum_col:
        sql     = (f'SELECT {ident(column)}, sum({ident(sum_col)}) as val FROM data '
                   f'GROUP BY {ident(column)} {order_by_agg("val", column)} LIMIT {limit}')
        agg_col = "val"
        title   = f"{sum_col} by {column}"
    elif avg_col:
        sql     = (f'SELECT {ident(column)}, avg({ident(avg_col)}) as val FROM data '
                   f'GROUP BY {ident(column)} {order_by_agg("val", column)} LIMIT {limit}')
        agg_col = "val"
        title   = f"avg {avg_col} by {column}"
    else:
        sql     = (f'SELECT {ident(column)}, count(*) as count FROM data '
                   f'GROUP BY {ident(column)} {order_by_agg("count", column)} LIMIT {limit}')
        agg_col = "count"
        title   = column
    result = run_query(ds, sql)
    render_bar([(r[column], r[agg_col]) for r in result.rows], title=title, width=width)


@app.command()
def hist(
    column: str = typer.Argument(..., help="Numeric column"),
    bins: int = typer.Option(10, "--bins"),
    width: int | None = typer.Option(None, "--width"),
):
    """Show a histogram of a numeric column."""
    ds = _ds()
    width = chart_width(width)
    [column] = require_numeric(ds, column)
    render_histogram(numeric_bins(ds, column, bins), title=column, width=width)


@app.command()
def scatter(
    x_col: str = typer.Argument(..., help="X-axis numeric column"),
    y_col: str = typer.Argument(..., help="Y-axis numeric column"),
    width: int | None = typer.Option(None, "--width"),
    height: int = typer.Option(20, "--height"),
):
    """Show a scatter plot of two numeric columns."""
    ds = _ds()
    width = chart_width(width)
    x_col, y_col = require_numeric(ds, x_col, y_col)
    render_scatter(scatter_grid(ds, x_col, y_col),
                   x_label=x_col, y_label=y_col, width=width, height=height)


@app.command()
def spark(
    column: str = typer.Argument(..., help="Numeric column"),
    by: str | None = typer.Option(None, "--by", help="Order-by column"),
    width: int | None = typer.Option(None, "--width", help="Sparkline length in glyphs"),
):
    """Show a sparkline of a numeric column."""
    ds = _ds()
    [column] = require_numeric(ds, column)
    [by] = require_columns(ds, by)
    # A sparkline is one glyph wide per point, so ask for no more points than
    # fit on a line: without this a large column became a one-line wall of text.
    points = chart_width(width) or max(20, (console.width or 80) - 4)
    render_sparkline(
        spark_series(ds, column, order_by=by, points=points),
        title=f"{column} by {by}" if by else column,
    )


@app.command()
def composition(
    column: str = typer.Argument(..., help="Column for categories"),
    sum_col: str | None = typer.Option(None, "--sum", help="Column to sum (default: count)"),
    limit: int | None = typer.Option(None, "--limit", "-l"),
    width: int | None = typer.Option(None, "--width"),
):
    """Show percentage composition breakdown (pie chart replacement)."""
    ds = _ds()
    limit = limit_or_default(limit, 20)
    width = chart_width(width)
    column, sum_col = require_columns(ds, column, sum_col)
    if sum_col:
        sql   = (f'SELECT {ident(column)}, sum({ident(sum_col)}) as val FROM data '
                 f'GROUP BY {ident(column)} {order_by_agg("val", column)} LIMIT {limit}')
        title = f"{sum_col} composition by {column}"
    else:
        sql   = (f'SELECT {ident(column)}, count(*) as val FROM data '
                 f'GROUP BY {ident(column)} {order_by_agg("val", column)} LIMIT {limit}')
        title = f"composition by {column}"
    result = run_query(ds, sql)
    render_composition(
        [(r[column], float(r["val"] or 0)) for r in result.rows],
        title=title,
        width=width,
    )


@app.command()
def box(
    column: str = typer.Argument(..., help="Numeric column"),
    width: int | None = typer.Option(None, "--width"),
):
    """Show a box plot (min, q1, median, q3, max) for a numeric column."""
    ds     = _ds()
    width = chart_width(width) or 60
    [column] = require_numeric(ds, column)
    render_box(box_stats(ds, column), title=column, width=width)


@app.command()
def outliers(
    column: str = typer.Argument(..., help="Numeric column to scan"),
    limit: int | None = typer.Option(None, "--limit", "-l"),
):
    """Show outliers using IQR rule (values outside Q1 - 1.5·IQR or Q3 + 1.5·IQR)."""
    ds = _ds()
    limit = limit_or_default(limit, 50)
    [column] = require_numeric(ds, column)
    c = ident(column)
    sql = f"""
        WITH stats AS (
            SELECT
                quantile_cont({c}, 0.25) AS q1,
                quantile_cont({c}, 0.75) AS q3
            FROM data
        ),
        bounds AS (
            SELECT q1, q3, q3 - q1 AS iqr,
                   q1 - 1.5 * (q3 - q1) AS lower,
                   q3 + 1.5 * (q3 - q1) AS upper
            FROM stats
        )
        SELECT d.*, b.lower, b.upper
        FROM data d, bounds b
        WHERE d.{c} < b.lower OR d.{c} > b.upper
        -- Order by distance from the fence so a LIMIT keeps the most extreme
        -- outliers from BOTH tails, not just the largest values.
        ORDER BY greatest(b.lower - d.{c}, d.{c} - b.upper) DESC, d.rowid
        LIMIT {limit}
    """
    result = run_query(ds, sql)
    if not result.rows:
        console.print(f"\n  [dim]No outliers found in [bold]{column}[/bold] (IQR rule)[/dim]\n")
        return
    # Strip internal bound columns from display
    display_cols = [c for c in result.columns if c not in ("lower", "upper")]
    from dv.core.datasource import ResultView
    display = ResultView(columns=display_cols, rows=result.rows, metadata=result.metadata)
    render_table(display, title=f"OUTLIERS: {column}")
    console.print("  [dim]Rule: outside Q1 - 1.5*IQR or Q3 + 1.5*IQR[/dim]\n")


@app.command()
def heatmap(
    row_col: str = typer.Argument(..., help="Row dimension column"),
    col_col: str = typer.Argument(..., help="Column dimension column"),
):
    """Show a heatmap of two categorical columns."""
    ds = _ds()
    row_col, col_col = require_columns(ds, row_col, col_col)
    render_heatmap(cross_counts(ds, row_col, col_col),
                   title=f"{row_col} {charset().times} {col_col}")


@app.command()
def city(
    row_col: str = typer.Argument(..., help="Column down the right side (dates become months)"),
    col_col: str = typer.Argument(..., help="Column along the left side (dates become months)"),
    sum_col: str | None = typer.Option(None, "--sum", help="Amount column (default: count)"),
    height: int = typer.Option(30, "--height", min=10),
):
    """Show two columns as a wireframe city whose buildings are as tall as the amount."""
    ds = _ds()
    row_col, col_col = require_columns(ds, row_col, col_col)
    [sum_col] = require_numeric(ds, sum_col)
    render_city(*cross_totals(ds, row_col, col_col, sum_col), height,
                title=f"{sum_col or 'count'} by {row_col} and {col_col}")


@app.command()
def timeline(
    start: str = typer.Option(..., "--start", help="Start date column"),
    end: str = typer.Option(..., "--end", help="End date column"),
    label: str = typer.Option(..., "--label", help="Label column"),
    width: int | None = typer.Option(None, "--width"),
):
    """Show a timeline chart."""
    ds = _ds()
    width = chart_width(width) or 60
    start, end, label = require_columns(ds, start, end, label)
    result = run_query(ds, f'SELECT {ident(label)}, {ident(start)}, {ident(end)} FROM data '
                           f'{order_by_row(start, desc=False)}')
    render_timeline(result.rows, start_col=start, end_col=end, label_col=label, width=width)


@app.command()
def gantt(
    start: str = typer.Option(..., "--start", help="Start date column"),
    end: str = typer.Option(..., "--end", help="End date column"),
    label: str = typer.Option(..., "--label", help="Label column"),
    status: str | None = typer.Option(None, "--status", help="Status column"),
    progress_col: str | None = typer.Option(None, "--progress", help="Progress (0-100) column"),
    width: int | None = typer.Option(None, "--width"),
):
    """Show a Gantt chart with status-based bar styling."""
    ds = _ds()
    width = chart_width(width) or 40
    start, end, label, status, progress_col = require_columns(
        ds, start, end, label, status, progress_col)
    cols = [label, start, end]
    if status:
        cols.append(status)
    if progress_col:
        cols.append(progress_col)
    col_expr = ", ".join(ident(c) for c in cols)
    result = run_query(ds, f"SELECT {col_expr} FROM data {order_by_row(start, desc=False)}")
    render_gantt(
        result.rows,
        start_col=start,
        end_col=end,
        label_col=label,
        status_col=status,
        progress_col=progress_col,
        width=width,
    )


@app.command()
def tree(
    path: str = typer.Option(..., "--path", help="Slash-separated column names for hierarchy"),
):
    """Show data as a tree using hierarchical columns."""
    ds = _ds()
    path_cols = [c.strip() for c in path.split("/") if c.strip()]
    if not path_cols:
        raise DvError("Empty --path", hint="Use --path col1/col2/col3")
    path_cols = require_columns(ds, *path_cols)
    col_expr = ", ".join(ident(c) for c in path_cols)
    render_tree(run_query(ds, f"SELECT {col_expr} FROM data").rows, path_cols=path_cols)


@app.command()
def graph(
    source: str = typer.Option("source", "--from", help="Column naming where each link starts"),
    target: str = typer.Option("target", "--to", help="Column naming where it leads"),
    node: str | None = typer.Option(None, "--node", help="Show only what surrounds this node"),
    depth: int = typer.Option(1, "--depth", help="How many links away from --node to go"),
    limit: int | None = typer.Option(None, "--limit", "-l", help="Most nodes to draw"),
    three_d: bool = typer.Option(False, "--3d", help="Turn the graph in 3D (q quits)"),
):
    """Draw links between nodes as a flowchart, from one row per link."""
    ds = _ds()
    source, target = require_columns(ds, source, target)
    limit = limit_or_default(limit, 80 if three_d else 30)
    render = render_graph3d if three_d else render_graph
    render(load_graph(ds, source, target, limit, node, depth),
           title=f"{source} {charset().arrow} {target}")


@app.command()
def sequence(
    source: str = typer.Option("source", "--from", help="Column naming who sends"),
    target: str = typer.Option("target", "--to", help="Column naming who receives"),
    label: str | None = typer.Option(None, "--label", help="Column with the message"),
    by: str | None = typer.Option(None, "--by", help="Order-by column (default: file order)"),
    limit: int | None = typer.Option(None, "--limit", "-l", help="Most messages to draw"),
):
    """Draw messages between participants in order, from one row per message."""
    ds = _ds()
    source, target, label, by = require_columns(ds, source, target, label, by)
    text = f"coalesce({ident(label)}::VARCHAR, '')" if label else "''"
    result = run_query(ds, f"""
        SELECT {ident(source)}::VARCHAR AS a, {ident(target)}::VARCHAR AS b, {text} AS label,
               count(*) OVER () AS total
        FROM data WHERE {ident(source)} IS NOT NULL AND {ident(target)} IS NOT NULL
        ORDER BY {ident(by) + ", " if by else ""}rowid LIMIT {limit_or_default(limit, 40)}
    """)
    render_sequence([(r["a"], r["b"], r["label"]) for r in result.rows],
                    total=result.rows[0]["total"] if result.rows else 0,
                    title=f"{source} {charset().arrow} {target}")


@app.command()
def kanban(
    status: str = typer.Argument(..., help="Column naming each card's place on the board"),
    label: str = typer.Option(..., "--label", help="Column with the card's text"),
    limit: int | None = typer.Option(None, "--limit", "-l", help="Most cards per column"),
):
    """Show rows as cards on a board, one column per status."""
    ds = _ds()
    status, label = require_columns(ds, status, label)
    result = run_query(ds, f"""
        WITH cards AS (
            SELECT coalesce({ident(status)}::VARCHAR, '(none)') AS status,
                   coalesce({ident(label)}::VARCHAR, '(none)') AS label, rowid AS pos FROM data
        ), placed AS (
            SELECT *, row_number() OVER (PARTITION BY status ORDER BY pos) AS nth,
                   count(*) OVER (PARTITION BY status) AS total,
                   min(pos) OVER (PARTITION BY status) AS first FROM cards
        )
        SELECT status, total, list(label ORDER BY pos) AS cards FROM placed
        WHERE nth <= {limit_or_default(limit, 10)} GROUP BY status, total, first ORDER BY first
    """)
    render_kanban([(r["status"], r["total"], r["cards"]) for r in result.rows],
                  title=f"{label} by {status}")


@app.command()
def sankey(
    stages: list[str] = typer.Argument(
        None, help="Columns to split the rows by, in turn (instead of --from and --to)"),
    source: str = typer.Option("source", "--from", help="Column naming where each flow starts"),
    target: str = typer.Option("target", "--to", help="Column naming where it goes"),
    sum_col: str | None = typer.Option(None, "--sum", help="Amount column (default: count)"),
    limit: int | None = typer.Option(None, "--limit", "-l", help=(
        "Most flows to draw, or names per column when columns are given")),
):
    """Draw amounts flowing between nodes as bands as thick as the amount."""
    ds = _ds()
    [sum_col] = require_numeric(ds, sum_col)
    if stages and len(stages) < 2:
        raise DvError("sankey needs at least two columns", hint="Try: dv <file> sankey col1 col2")
    names = require_columns(ds, *(stages or [source, target]))
    if stages:
        flow = staged_flow(ds, names, sum_col, limit_or_default(limit, 8))
    else:
        flow = linked_flow(ds, *names, sum_col, limit_or_default(limit, 30))
    render_sankey(flow, title=f"{sum_col or 'count'}: {f' {charset().arrow} '.join(names)}")


@app.command()
def treemap(
    levels: list[str] = typer.Argument(..., help="Column to split by, and one to split those by"),
    sum_col: str | None = typer.Option(None, "--sum", help="Amount column (default: count)"),
    limit: int | None = typer.Option(None, "--limit", "-l", help="Most names per column"),
    height: int = typer.Option(24, "--height", min=6),
):
    """Show parts of a whole as tiles whose area is the amount."""
    ds = _ds()
    if len(levels) > 2:
        raise DvError("treemap takes one or two columns",
                      hint="For more levels use sankey or tree.")
    levels = require_columns(ds, *levels)
    [sum_col] = require_numeric(ds, sum_col)
    rows, skipped = parts(ds, levels, sum_col, limit_or_default(limit, 20))
    render_treemap(rows, levels, skipped, height,
                   title=f"{sum_col or 'count'} by {' / '.join(levels)}")


@app.command()
def radar(
    label: str = typer.Argument(..., help="Column naming each shape"),
    axes: list[str] = typer.Argument(..., help="Three to twelve numeric columns"),
    limit: int | None = typer.Option(None, "--limit", "-l", help="Most shapes to draw"),
    top: float | None = typer.Option(None, "--max", help=(
        "Where every axis ends (default: the largest value on each)")),
    height: int = typer.Option(21, "--height", min=9),
):
    """Compare a few items across several numeric columns (averaged per item)."""
    ds = _ds()
    [label] = require_columns(ds, label)
    axes = require_numeric(ds, *axes)
    if not 3 <= len(axes) <= 12:
        raise DvError(f"radar needs 3 to 12 numeric columns, got {len(axes)}",
                      hint="Try: dv <file> radar name col1 col2 col3")
    means = ", ".join(f"avg({ident(a)})::DOUBLE" for a in axes)
    rows = get_connection(ds).execute(f"""
        SELECT {ident(label)}::VARCHAR, {means}, count(*) OVER () FROM data
        WHERE {ident(label)} IS NOT NULL GROUP BY 1 ORDER BY min(rowid) LIMIT ?
    """, [min(max(1, limit_or_default(limit, 4)), 26)]).fetchall()
    render_radar([(r[0], list(r[1:-1])) for r in rows], axes, total=rows[0][-1] if rows else 0,
                 top=top, height=height, title=f"{label}: {', '.join(axes)}")


@app.command()
def quadrant(
    x: str = typer.Argument(..., help="Numeric column for left to right"),
    y: str = typer.Argument(..., help="Numeric column for bottom to top"),
    label: str = typer.Option(..., "--label", help="Column naming each item"),
    split_x: float | None = typer.Option(None, "--split-x", help="Default: the median"),
    split_y: float | None = typer.Option(None, "--split-y", help="Default: the median"),
    zones: str | None = typer.Option(None, "--zones", help=(
        "Four names, comma-separated: top left, top right, bottom left, bottom right")),
    limit: int | None = typer.Option(None, "--limit", "-l", help="Most items to place"),
    height: int = typer.Option(20, "--height", min=9),
):
    """Place items in four zones by two numeric columns."""
    ds = _ds()
    [label] = require_columns(ds, label)
    x, y = require_numeric(ds, x, y)
    names = [z.strip() for z in zones.split(",")] if zones else None
    if names and len(names) != 4:
        raise DvError(f"--zones needs four names, got {len(names)}",
                      hint='Try: --zones "Do now,Plan,Maybe,Avoid"')
    conn = get_connection(ds)
    known = f"FROM data WHERE {ident(x)} IS NOT NULL AND {ident(y)} IS NOT NULL"
    total, mid_x, mid_y = conn.execute(
        f"SELECT count(*), median({ident(x)})::DOUBLE, median({ident(y)})::DOUBLE {known}"
    ).fetchone()
    items = conn.execute(
        f"SELECT coalesce({ident(label)}::VARCHAR, '(none)'), {ident(x)}::DOUBLE, "
        f"{ident(y)}::DOUBLE {known} ORDER BY rowid LIMIT {limit_or_default(limit, 40)}").fetchall()
    split = (mid_x if split_x is None else split_x, mid_y if split_y is None else split_y)
    render_quadrant(items, split, x, y, names, total, height)


@app.command()
def journey(
    label: str = typer.Option("task", "--label", help="Column naming each step"),
    score: str = typer.Option("score", "--score", help="Numeric column: how it went"),
    part: str | None = typer.Option(None, "--section", help="Column grouping the steps"),
    who: str | None = typer.Option(None, "--who", help="Column naming who took part"),
    limit: int | None = typer.Option(None, "--limit", "-l", help="Most steps to draw"),
):
    """Follow steps in order and how each one went, from one row per step."""
    ds = _ds()
    label, part, who = require_columns(ds, label, part, who)
    [score] = require_numeric(ds, score)
    text = [f"coalesce({ident(c)}::VARCHAR, '')" if c else "''" for c in (part, label, who)]
    rows = get_connection(ds).execute(f"""
        SELECT {text[0]}, {text[1]}, {ident(score)}::DOUBLE, {text[2]}, count(*) OVER ()
        FROM data WHERE {ident(score)} IS NOT NULL
        ORDER BY rowid LIMIT {limit_or_default(limit, 40)}
    """).fetchall()
    render_journey([r[:4] for r in rows], rows[0][4] if rows else 0, title=f"{score} by {label}")


@app.command()
def gitgraph(
    commit: str = typer.Option("commit", "--id", help="Column with each commit's id"),
    parents: str = typer.Option("parents", "--parents", help="Column with its parents' ids, "
                                                             "separated by spaces"),
    label: str | None = typer.Option(None, "--label", help="Column with the message"),
    refs: str | None = typer.Option(None, "--refs", help="Column with branch or tag names"),
    limit: int | None = typer.Option(None, "--limit", "-l", help="Most commits to draw"),
):
    """Draw commits with lines to their parents, newest first."""
    ds = _ds()
    commit, parents, label, refs = require_columns(ds, commit, parents, label, refs)
    text = [f"coalesce({ident(c)}::VARCHAR, '')" if c else "''" for c in (parents, refs, label)]
    rows = get_connection(ds).execute(
        f"SELECT {ident(commit)}::VARCHAR, {', '.join(text)} FROM data "
        f"WHERE {ident(commit)} IS NOT NULL ORDER BY rowid").fetchall()
    commits = {r[0]: Commit(r[0], r[1].split(), r[2], r[3]) for r in rows}
    render_gitgraph(list(commits.values()), limit_or_default(limit, 40), title="commits")


@app.command()
def er(
    depth: int = typer.Option(1, "--depth", help="How many links away from --table to go"),
    limit: int | None = typer.Option(None, "--limit", "-l", help="Most tables to draw"),
):
    """Draw a database's tables and foreign keys (SQLite or DuckDB)."""
    ds = _ds()
    schema = load_schema(ds)
    render_er(schema, key_graph(ds, schema, depth, limit_or_default(limit, 20)),
              title=f"tables in {ds.path.name}")


@app.command()
def calendar(
    date_col: str = typer.Option(..., "--date", help="Date column"),
    value_col: str | None = typer.Option(None, "--value", help="Value column (default: count)"),
):
    """Show a calendar heatmap (weekday × month grid)."""
    ds     = _ds()
    date_col, value_col = require_columns(ds, date_col, value_col)
    render_calendar(daily_totals(ds, date_col, value_col),
                    title=f"{value_col or 'activity'} calendar")

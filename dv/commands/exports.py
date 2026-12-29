"""Diffing, saved views, and file export commands."""

import difflib
from pathlib import Path

import typer

from dv.app import (
    app,
    config,
)
from dv.app import (
    ds as _ds,
)
from dv.app import (
    where as _where,
)
from dv.core.detect import make_datasource
from dv.core.diff import OTHER, compare
from dv.core.errors import DvError
from dv.core.query import get_connection, require_columns, run_query
from dv.core.schema import get_schema
from dv.core.sql import agg_expr, ident, order_by_agg
from dv.core.stats import get_summary
from dv.render.charts import render_bar
from dv.render.diff import render_diff
from dv.render.export import export_html, export_markdown
from dv.render.json_out import json_mode, no_json_form
from dv.render.table import render_table
from dv.render.theme import charset, console, warn


@app.command()
def diff(
    other: Path = typer.Argument(..., help="Second file to compare against"),
    key: str = typer.Option(..., "--key", help="Key column for row matching"),
):
    """Compare this file against another file row by row."""
    ds_a = _ds()
    if not other.exists():
        raise DvError(f"File not found: {other}")
    # The filter names the data dv is looking at, so it applies to both sides.
    ds_b = make_datasource(other, where=_where(), decimal=ds_a.decimal)
    ds_b.table_name = OTHER
    get_connection(ds_b, beside=ds_a)
    [key] = require_columns(ds_a, key)
    require_columns(ds_b, key)

    found = compare(ds_a, ds_b, key)
    for name, repeats in zip((ds_a.path.name, other.name), found.repeats, strict=True):
        if repeats:
            warn(f"{name} has {repeats:,} rows whose {key} a later row has too",
                 hint="Only the last row of each is compared; a key should name one row.")
    render_diff(found, title=f"DIFF: {ds_a.path.name} {charset().arrow} {other.name}")


def _report_data(ds):
    """Schema, summary and one categorical chart — shared by both exporters."""
    schema_info = get_schema(ds)
    stats = get_summary(ds, schema_info)   # reuse the schema instead of recomputing

    chart_rows = []
    for col in schema_info.columns:
        if col.inferred_type == "text" and col.unique <= 30:
            result = run_query(
                ds,
                f"SELECT {ident(col.name)}, count(*) AS count FROM data "
                f"GROUP BY {ident(col.name)} {order_by_agg('count', col.name)} LIMIT 20",
            )
            chart_rows.append((col.name, [(r[col.name], r["count"]) for r in result.rows]))
            break

    return schema_info, stats, chart_rows or None


@app.command(name="export-md")
def export_md(output: Path = typer.Argument(..., help="Output markdown file")):
    """Export a Markdown report of the file."""
    if json_mode():
        raise no_json_form("export-md")     # before the file is written, not after
    ds = _ds()
    export_markdown(output, *_report_data(ds), where=_where())
    console.print(f"[green]OK[/green] wrote {output}")


@app.command(name="export-html")
def export_html_cmd(output: Path = typer.Argument(..., help="Output HTML file")):
    """Export a self-contained HTML report of the file."""
    if json_mode():
        raise no_json_form("export-html")
    ds = _ds()
    export_html(output, *_report_data(ds), where=_where())
    console.print(f"[green]OK[/green] wrote {output}")


@app.command()
def alias(name: str = typer.Argument(..., help="Alias name defined in .dv.yml")):
    """Run a saved view from the `aliases` section of .dv.yml."""
    ds = _ds()
    cfg = config()
    if not cfg.aliases:
        raise DvError(
            "No aliases defined",
            hint=f"Add an `aliases:` section to {cfg.path or '.dv.yml'}",
        )
    spec = cfg.aliases.get(name)
    if spec is None:
        close = difflib.get_close_matches(name, list(cfg.aliases), n=1, cutoff=0.5)
        hint = (f"Did you mean {close[0]!r}?" if close
                else f"Defined: {', '.join(sorted(cfg.aliases))}")
        raise DvError(f"Unknown alias {name!r}", hint=hint)
    if not isinstance(spec, dict):
        raise DvError(f"Alias {name!r} must be a mapping of options")

    group_col = spec.get("group_by")
    if not group_col:
        raise DvError(f"Alias {name!r} needs a `group_by:` key",
                      hint="e.g.  money:\n    group_by: category\n    sum: amount")
    sum_col = spec.get("sum")
    avg_col = spec.get("avg")
    limit = spec.get("limit", 20)
    if not isinstance(limit, int):
        raise DvError(f"Alias {name!r} has limit: {limit!r}, which is not a whole number")
    group_col, sum_col, avg_col = require_columns(ds, group_col, sum_col, avg_col)

    agg, value_col, label = agg_expr(sum_col, avg_col)
    g = ident(group_col)
    result = run_query(
        ds,
        f"SELECT {g}, {agg} FROM data GROUP BY {g} "
        f"{order_by_agg(value_col, group_col)} LIMIT {int(limit)}",
    )
    render_table(result, title=f"alias: {name}")
    if spec.get("bar", True) and result.rows:
        render_bar([(str(r[group_col]), float(r[value_col] or 0)) for r in result.rows],
                   title=f"{label} by {group_col}")

"""Database tables as boxes, linked by their foreign keys."""

from rich.markup import escape
from rich.text import Text

from dv.core.er import Schema
from dv.core.graph import Graph
from dv.render.common import section, subsection
from dv.render.graph import _break_loops, _components, _print, _size, layout, short_name
from dv.render.json_out import emit, json_mode
from dv.render.theme import charset, console

_MAX_COLUMNS = 12


def _body(schema: Schema, name: str, types: bool, keys_only: bool) -> list[str]:
    """A table's columns, marked pk (primary key) or fk (foreign key)."""
    table = schema.tables.get(name)
    if table is None:                   # a foreign key can name a table that is not there
        return [" (missing)"]
    foreign = {c.lower() for k in schema.keys if k.table == name for c in k.columns}
    rows = []
    for column, kind in table.columns:
        marks = [m for m, on in (("pk", column in table.primary),
                                 ("fk", column.lower() in foreign)) if on]
        rows.append((short_name(column), short_name(kind, 12) if types else "", " ".join(marks)))
    shown = [r for r in rows if r[2]] if keys_only else rows
    if len(shown) > _MAX_COLUMNS:       # keys matter most, but the table's own order is kept
        keep = set(sorted(range(len(shown)), key=lambda i: not shown[i][2])[:_MAX_COLUMNS - 1])
        shown = [r for i, r in enumerate(shown) if i in keep]
    widths = [max((len(r[i]) for r in shown), default=0) for i in range(3)]
    lines = [" " + " ".join(v.ljust(w) for v, w in zip(r, widths, strict=True) if w) for r in shown]
    if len(shown) < len(rows):
        lines.append(f" +{len(rows) - len(shown)} more")
    return lines


def render_er(schema: Schema, graph: Graph, title: str) -> None:
    if json_mode():
        emit("er", {
            "tables": [{"name": t.name, "primary_key": t.primary,
                        "columns": [{"name": c, "type": k} for c, k in t.columns]}
                       for t in schema.tables.values()],
            "foreign_keys": [{"table": k.table, "columns": k.columns, "references": k.parent,
                              "referenced_columns": k.parent_columns} for k in schema.keys],
        })
        return
    section(escape(title))
    links = [(a, b) for a, b, _ in graph.links]
    linked = {t for k in schema.keys for t in (k.table, k.parent)}
    alone = [t for t in schema.tables if t not in linked] if graph.focus is None else []
    nodes = graph.nodes
    _, loops, order = _break_loops(nodes, links)
    looped = set(loops)
    colours = {n: i for i, n in enumerate(nodes)}
    room = (console.width or 80) - 2
    for group in _components(nodes, links):
        part = [n for n in order if n in group]
        own = [link for link in links if link[0] in group and link not in looped]
        for types, keys_only in ((True, False), (False, False), (False, True)):
            canvas = layout(part, own, False, graph.focus,
                            {n: _body(schema, n, types, keys_only) for n in part}, colours)
            if _size(canvas)[1] <= room:
                break
        else:
            canvas = min((layout(part, own, down, graph.focus, group=colours)
                          for down in (False, True)),
                         key=lambda c: _size(c)[1])
        if _size(canvas)[1] <= room:
            _print(canvas)
        else:
            console.print(f"  [dim]{len(part)} linked tables are too wide to draw; "
                          "draw part of them with --table.[/dim]\n")

    keys = [k for k in schema.keys if (k.table, k.parent) in set(links)]
    if keys:
        subsection("foreign keys")
        for k in keys:
            line = Text.assemble("  ", (k.table, "bold cyan"), f".{', '.join(k.columns)} "
                                 f"{charset().arrow} ", (k.parent, "bold cyan"),
                                 f".{', '.join(k.parent_columns)}" if k.parent_columns else "")
            if (k.table, k.parent) in looped:
                line.append("  (loops back, so not drawn)", style="dim")
            console.print(line)
        console.print()
    if alone:
        subsection("tables with no foreign keys")
        for name in alone:
            console.print(Text.assemble("  ", (name, "bold cyan"), "  ", ", ".join(
                c for c, _ in schema.tables[name].columns)))
        console.print()
    if graph.focus is None and len(nodes) < graph.total_nodes:
        console.print(f"  [dim]The {len(nodes)} most linked of {graph.total_nodes} linked tables; "
                      "raise --limit, or put --table <name> before the file.[/dim]\n")

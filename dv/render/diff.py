from rich.markup import escape

from dv.core.diff import Diff
from dv.render.common import section, simple_table, subsection
from dv.render.json_out import emit, json_mode
from dv.render.theme import console


def _fmt(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)


def render_diff(diff: Diff, title: str = "") -> None:
    """Draw what `core.diff.compare` found."""
    key = diff.key
    changed = [(k, [(col, _fmt(before), _fmt(after)) for col, before, after in fields])
               for k, fields in diff.changed]

    if json_mode():
        emit("diff", {
            "key": key,
            "added":   diff.added,
            "removed": diff.removed,
            "changed": [
                {key: k, "fields": [
                    {"field": col, "before": before, "after": after}
                    for col, before, after in fields
                ]}
                for k, fields in changed
            ],
            "columns_added":   diff.columns_added,
            "columns_removed": diff.columns_removed,
        })
        return

    _title = title or "DIFF"
    section(_title)
    console.print(f"  [green]Added:[/green]    {len(diff.added)}")
    console.print(f"  [red]Removed:[/red]   {len(diff.removed)}")
    console.print(f"  [yellow]Changed:[/yellow]   {len(changed)}")
    # A column only one file has is said once, not as a change to every row.
    for label, names in (("[green]New columns:[/green]   ", diff.columns_added),
                         ("[red]Gone columns:[/red]  ", diff.columns_removed)):
        if names:
            console.print(f"  {label}{escape(', '.join(names))}")
    console.print()

    if changed:
        subsection("changed")
        t = simple_table()
        t.add_column(key,      style="bold")
        t.add_column("field")
        t.add_column("before", style="red dim")
        t.add_column("after",  style="green")
        for k, fields in changed:
            for i, (col, va, vb) in enumerate(fields):
                t.add_row(k if i == 0 else "", col, va, vb)
        console.print(t)
        console.print()

    non_key = [c for c in diff.columns if c != key][:5]

    if diff.added:
        subsection("added")
        t = simple_table()
        t.add_column(key, style="green bold")
        for c in non_key:
            t.add_column(c)
        for r in diff.added:
            t.add_row(str(r[key]), *[_fmt(r.get(c)) for c in non_key])
        console.print(t)
        console.print()

    if diff.removed:
        subsection("removed")
        t = simple_table()
        t.add_column(key, style="red bold")
        for c in non_key:
            t.add_column(c)
        for r in diff.removed:
            t.add_row(str(r[key]), *[_fmt(r.get(c)) for c in non_key])
        console.print(t)
        console.print()

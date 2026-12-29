"""Shared render primitives.

Renderers previously each carried their own copies of these: `_to_date` in
four places, four bar builders, eight progress bars, twelve key/value blocks,
and twenty-six identical Rich table constructions.
"""

from datetime import date

from rich.rule import Rule
from rich.table import Table as RichTable
from rich.text import Text

from dv.render.colour import gradient, hue, mix, on, shaded
from dv.render.colour import style as tint
from dv.render.theme import (
    charset,
    console,
    date_format,
    overflow_mode,
    rich_colour,
    table_box,
)

# ── Dates ─────────────────────────────────────────────────────────────────────

# Written out: the ones in the `calendar` module follow the locale.
MONTH_ABBR    = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                 "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
WEEKDAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def to_date(value) -> date | None:
    """Coerce a cell value to a date, or None if it isn't one."""
    if value is None:
        return None
    if isinstance(value, date) and not hasattr(value, "hour"):
        return value
    if hasattr(value, "date"):
        return value.date()
    try:
        return date.fromisoformat(str(value)[:10])
    except (ValueError, TypeError):
        return None


def fmt_date(value) -> str:
    """Format a date cell using the configured date_format."""
    d = to_date(value)
    if d is None:
        return "" if value is None else str(value)
    return d.strftime(date_format())


# ── Numbers ───────────────────────────────────────────────────────────────────

def fmt_num(value, decimals: int = 2) -> str:
    """Format a number with thousands separators; ints stay integral."""
    if value is None:
        return f"{charset().emdash}"
    if isinstance(value, int) or (isinstance(value, float) and value.is_integer()):
        return f"{int(value):,}"
    return f"{value:,.{decimals}f}"


def threshold_style(value: float, good: float, warn: float, invert: bool = False) -> str:
    """green/yellow/red by threshold. Set invert when lower values are better."""
    if invert:
        if value <= good:
            return "green"
        return "yellow" if value <= warn else "red"
    if value >= good:
        return "green"
    return "yellow" if value >= warn else "red"


# ── Bars ──────────────────────────────────────────────────────────────────────

def bar(value: float, max_value: float, width: int) -> str:
    """A proportional bar in the active charset.

    A non-zero value always gets at least one glyph: rounding a small share
    down to an empty bar reads as "no data" rather than "a little".
    """
    drawn = charset().bar_of(value, max_value, width)
    if not drawn and value and max_value > 0:
        return charset().bar
    return drawn


def gauge(fraction: float, width: int) -> str:
    """A fixed-width [####----] bar in the active charset."""
    return charset().gauge(fraction, width)


def ramp(fraction: float) -> str:
    """A density glyph for a 0..1 fraction."""
    return charset().ramp(fraction)


def heat(share: float, width: int = 2, label: str = "") -> Text:
    """A coloured tile for a 0..1 share, or a density glyph where colour is not shown."""
    if not rich_colour():
        return Text(ramp(share).ljust(width))
    if share <= 0:
        return Text("·".center(width), style="dim")
    back = gradient(hue.heat, 0.12 + 0.88 * share)
    return Text(label.center(width), style=tint(on(back), back))


def heat_legend(low: str = "none", high: str = "high") -> Text:
    if not rich_colour():
        return Text(f"  Legend: {'  '.join(charset().density)}  ({low} {charset().arrow} {high})",
                    style="dim")
    return Text("  ").join([Text(f"  {low}", style="dim"),
                            Text().join(heat(i / 24, 1) for i in range(1, 25)),
                            Text(high, style="dim")])


def bar_stops(style: str) -> list:
    """The gradient for a bar of a named colour, dark to full."""
    colour = hue.named.get(style.removeprefix("bold "))
    if colour in (None, hue.accent):
        return hue.cool
    return [mix(hue.night, colour, 0.5), colour]


def bar_width(label_width: int, value_width: int, gutter: int = 8,
              requested: int | None = None) -> int:
    """Bar width that fits the terminal alongside its label and value."""
    if requested is not None:
        return max(1, requested)
    return max(10, (console.width or 80) - label_width - value_width - gutter)


# ── Layout ────────────────────────────────────────────────────────────────────

def rule(title: str = "", style: str = "dim", align: str = "left") -> Rule:
    """A Rule drawn with the active charset's horizontal character."""
    return Rule(title, style=style, align=align, characters=charset().h)


def section(title: str, subtitle: str = "", style: str = "bold cyan") -> None:
    """A left-aligned rule used as a section header.

    `subtitle` is the dim text after the title - the input filename, for the
    commands that name their source.
    """
    heading = f"[{style}]{title}[/{style}]"
    if subtitle:
        heading += f"  [dim]{subtitle}[/dim]"
    console.print()
    if rich_colour():
        edge = tint(hue.line)
        line = Text().append("╞═╡ ", edge).append_text(Text.from_markup(heading))
        line.append(" ╞", edge)
        line.append("═" * (console.width - line.cell_len - 1) + "╡", edge)
        console.print(line, no_wrap=True, overflow="ellipsis")
    else:
        console.print(rule(heading))
    console.print()


def subsection(title: str) -> None:
    """A dim rule naming a block *inside* a section, with no blank line above it.

    Sections separate; subsections group. The caller supplies its own leading
    blank when one is wanted, because most of these follow a table directly.
    """
    console.print(rule(f"[dim]{title}[/dim]"))
    console.print()


class _Table(RichTable):
    """A Rich table whose columns default to the charset's overflow mode.

    Rich hardcodes a Unicode ellipsis for overflow="ellipsis", so ASCII mode
    needs every column to fold instead — including ones added after
    construction.
    """

    def add_column(self, *args, **kwargs):
        kwargs.setdefault("overflow", overflow_mode())
        return super().add_column(*args, **kwargs)


def simple_table(*columns: str | tuple) -> RichTable:
    """The project's standard table. Columns are names or (name, kwargs) pairs."""
    table = _Table(box=table_box(), header_style="bold yellow", border_style="blue",
                   show_edge=False, padding=(0, 1))
    for col in columns:
        if isinstance(col, tuple):
            name, kwargs = col
            kwargs.setdefault("overflow", overflow_mode())
            table.add_column(name, **kwargs)
        else:
            table.add_column(col, overflow=overflow_mode())
    return table


def kv_pairs(pairs: list[tuple[str, object]], indent: str = "  ") -> None:
    """Aligned dim-key / value lines."""
    if not pairs:
        return
    key_width = max(len(str(k)) for k, _ in pairs)
    for key, value in pairs:
        console.print(f"{indent}[dim]{str(key).ljust(key_width)}[/dim]  {value}")


def bar_rows(
    items: list[tuple[str, float]],
    width: int | None = None,
    show_pct: bool = True,
    decimals: int = 2,
    style: str = "cyan",
) -> None:
    """A labelled bar chart with aligned values and optional share percentages."""
    if not items:
        console.print("[dim]No data[/dim]")
        return
    total = sum(v for _, v in items) or 1
    max_v = max(v for _, v in items) or 1
    label_w = max(len(str(label)) for label, _ in items)
    val_strs = [f"{v:,.{decimals}f}" for _, v in items]
    val_w = max(len(s) for s in val_strs)
    w = bar_width(label_w, val_w, gutter=14 if show_pct else 8, requested=width)

    for (label, value), val_str in zip(items, val_strs, strict=True):
        line = Text("  ")
        line.append(str(label).ljust(label_w))
        line.append("  ")
        line.append_text(shaded(bar(value, max_v, w).ljust(w), bar_stops(style), w))
        line.append(f"  {val_str.rjust(val_w)}")
        if show_pct:
            line.append(f"  {value / total * 100:>5.1f}%", style="dim")
        console.print(line)


def simple_table_heavy(*columns: str | tuple) -> RichTable:
    """`simple_table` with a rule under the body as well as the header."""
    table = simple_table(*columns)
    table.box = table_box(heavy=True)
    return table

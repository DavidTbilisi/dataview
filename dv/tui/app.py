"""One screen over the file: a table to move around in, and every command's output.

Only the table is drawn here. The other tabs run ordinary dv commands and show
what they print, so a chart looks the same as it does on the command line and
anything typed after `:` works here as well.
"""

import re
import shlex
from dataclasses import dataclass, field

import duckdb
from rich.cells import cell_len, set_cell_size
from typer.main import get_command

from dv.app import app, config
from dv.core.datasource import DataSource
from dv.core.errors import DvError
from dv.core.query import run_query
from dv.core.schema import ColumnInfo, get_schema
from dv.core.sql import ident, lit
from dv.render import theme
from dv.render.colour import RGB, hue, mix, on, style
from dv.render.screen import Event, Screen, events
from dv.render.theme import charset, console, err_console

TABS = ["Table", "Summary", "Schema", "Chart", "Query"]
TABLE, SUMMARY, SCHEMA, CHART, QUERY = range(5)
_PAGE = 200                 # rows fetched at a time
_WIDEST = 40                # characters a table column can take
_SIDE = 22                  # width of the chart list

_KIND = {"integer": "number", "float": "number", "date": "date", "datetime": "date"}
_KIND_COLOUR = {"number": "green", "date": "yellow", "text": "cyan"}
_PLAIN = str.maketrans("┌┐└┘├┤┬┴┼─│╘╛╧═", "+++++++++-|+++=")
_CODE = re.compile(r"(\x1b\[[\d;]*m)")


@dataclass(frozen=True)
class Field:
    """One choice of column for a chart."""

    name: str
    kind: str               # number, date, any, or any date (dates first)
    flag: str | None = None         # the option it is passed as; None for a plain argument
    optional: bool = False


_BY, _SUM = Field("by", "any"), Field("sum", "number", "--sum", optional=True)
_DATE = Field("date", "date", "--date")
CHARTS: list[tuple[str, list[str], list[Field]]] = [
    ("Bars", ["bar"], [_BY, _SUM]),
    ("Donut", ["composition"], [_BY, _SUM]),
    ("Groups", ["group-by"], [_BY, _SUM]),
    ("Histogram", ["hist"], [Field("of", "number")]),
    ("Box plot", ["box"], [Field("of", "number")]),
    ("Curve", ["spark"], [Field("of", "number"), Field("along", "date", "--by", optional=True)]),
    ("Scatter", ["scatter"], [Field("across", "number"), Field("up", "number")]),
    ("Heatmap", ["heatmap"], [Field("rows", "any"), Field("columns", "any")]),
    ("City", ["city"], [Field("rows", "any"), Field("columns", "any date"), _SUM]),
    ("Treemap", ["treemap"], [_BY, _SUM]),
    ("Calendar", ["calendar"], [_DATE, Field("value", "number", "--value", optional=True)]),
    ("Weeks", ["weekmap"], [_DATE, Field("value", "number", "--value", optional=True)]),
    ("Graph", ["graph"], [Field("from", "any", "--from"), Field("to", "any", "--to")]),
    ("Graph 3D", ["graph", "--3d"], [Field("from", "any", "--from"), Field("to", "any", "--to")]),
]
# Charts whose height is a setting rather than a result: rows needed around them.
_FRAMED = {"scatter": 10, "treemap": 8, "city": 7}

HELP = """
  Everywhere
    tab  shift-tab  1-5    change tab
    f                      filter with a SQL condition, e.g. amount > 100
    x                      clear the filter
    t                      next colour theme
    :                      run SQL, or any dv command, e.g. hist amount --bins 20
    r                      read the file again
    q                      quit

  Table
    arrows  page up/down  home  end    move         enter   show the whole row
    s       sort by this column: up, down, off      =       keep rows with this value
    /  n  N   find text, next, previous             c  g    chart or group this column

  Chart
    up  down      which chart                       page up/down   scroll
    left  right   its first column                  [  ]           its second column
    enter         open the 3D graph

  The mouse works too: click tabs, cells, headings and charts, and scroll.
  In a prompt, tab completes a column or command and up brings back earlier lines.
"""


def paint(text: str, fore: RGB | None = None, back: RGB | None = None, bold: bool = False) -> str:
    if not console.color_system:
        return f"\x1b[7m{text}\x1b[0m" if back and back != hue.bar else text
    return style(fore, back, bold).render(text, color_system=console._color_system)


def backdrop(line: str, row: int) -> str:
    """Put the dark screen behind a line, wherever it does not set a colour itself."""
    if not console.color_system:
        return line
    # The text colour too, as the terminal's own may be black.
    base = paint(" ", hue.paper, hue.lit if row % 2 else hue.night).split(" ")[0]
    return base + line.replace("\x1b[0m", "\x1b[0m" + base)


def clean(value: object) -> str:
    """A value on one line, with nothing in it the terminal would obey."""
    text = str(value)
    return text if text.isprintable() else "".join(
        ch if ch.isprintable() else " " for ch in text)


def fit(text: str, width: int, right: bool = False) -> str:
    """Exactly `width` characters across, shortened with an ellipsis if need be."""
    long = cell_len(text)
    if long > width:
        dots = "~" if charset().name == "ascii" else "…"
        return set_cell_size(text, width - 1) + dots if width > 1 else set_cell_size(text, width)
    return " " * (width - long) + text if right else text + " " * (width - long)


def clip(line: str, width: int) -> str:
    """Cut a line holding colour codes at `width`, and fill it up to there."""
    out, used = [], 0
    for part in _CODE.split(line):
        if part.startswith("\x1b"):
            out.append(part)
        elif used < width:
            room = width - used
            part = part if cell_len(part) <= room else set_cell_size(part, room)
            out.append(part)
            used += cell_len(part)
    return "".join(out) + "\x1b[0m" + " " * (width - used)


@dataclass
class Prompt:
    kind: str               # filter, find or run
    label: str
    text: str = ""
    at: int = 0
    past: int = 0           # how far back in the history

    def __post_init__(self):
        self.at = len(self.text)

    def key(self, key: str) -> None:
        if key in ("\x7f", "\b") and self.at:
            self.text = self.text[:self.at - 1] + self.text[self.at:]
            self.at -= 1
        elif key == "delete":
            self.text = self.text[:self.at] + self.text[self.at + 1:]
        elif key == "\x15":                         # ctrl-u
            self.text, self.at = self.text[self.at:], 0
        elif key in ("left", "right"):
            self.at = max(0, min(len(self.text), self.at + (1 if key == "right" else -1)))
        elif key in ("home", "\x01"):
            self.at = 0
        elif key in ("end", "\x05"):
            self.at = len(self.text)
        elif len(key) == 1 and key.isprintable():
            self.text = self.text[:self.at] + key + self.text[self.at:]
            self.at += 1


@dataclass
class Tui:
    ds: DataSource
    read: object
    tab: int = TABLE
    row: int = 0            # the cell the cursor is on
    col: int = 0
    top: int = 0            # the first row and column in view
    left: int = 0
    sort: tuple[str, bool] | None = None            # column, descending
    find: str = ""
    whole: bool = False     # showing one row in full
    helping: bool = False
    chart: int = 0
    scroll: int = 0
    ran: list[str] | None = None                    # what the Query tab shows
    prompt: Prompt | None = None
    message: tuple[str, bool] | None = None         # text, whether it is an error
    history: dict[str, list[str]] = field(default_factory=lambda: {"filter": [], "find": [],
                                                                    "run": []})

    def __post_init__(self):
        self.base = self.ds.where               # a --where from the command line always applies
        self.filter = ""
        self.group = get_command(app)
        self.picked: dict[tuple[int, int], str | None] = {}
        self.spots: list[tuple[int, int, int, str, int]] = []       # row, from, to, what, which
        self.width, self.height = 80, 24
        self.load()

    # ── Data ──────────────────────────────────────────────────────────────────

    def load(self) -> None:
        """Take in the table as it now is, after a filter, a reload or a query."""
        self.schema = get_schema(self.ds)
        self.columns: list[ColumnInfo] = self.schema.columns
        self.total = self.schema.row_count
        self.pages: dict[int, list[dict]] = {}
        self.outputs: dict[tuple, list[str]] = {}
        self.row = max(0, min(self.row, self.total - 1))
        self.col = max(0, min(self.col, len(self.columns) - 1))
        if self.sort and self.sort[0] not in [c.name for c in self.columns]:
            self.sort = None

    def order(self) -> str:
        """Always ends with the file's order, so that pages of ties do not overlap."""
        by = f"{ident(self.sort[0])} {'DESC' if self.sort[1] else 'ASC'} NULLS LAST, " \
            if self.sort else ""
        return f"ORDER BY {by}rowid"

    def at(self, row: int) -> dict:
        page = row // _PAGE
        if page not in self.pages:
            if len(self.pages) > 20:
                self.pages.clear()
            self.pages[page] = run_query(self.ds, f"SELECT * FROM data {self.order()} "
                                         f"LIMIT {_PAGE} OFFSET {page * _PAGE}").rows
        return self.pages[page][row % _PAGE]

    def refilter(self, condition: str) -> None:
        """Load the file again with this condition, or keep what there is if it fails."""
        before = self.ds.where, self.ds.connection
        self.ds.where = " AND ".join(f"({c})" for c in (self.base, condition) if c) or None
        self.ds.connection = None
        try:
            self.load()
        except Exception:
            self.ds.close()
            self.ds.where, self.ds.connection = before
            raise
        if before[1] is not None:
            before[1].close()
        self.filter, self.row, self.top, self.scroll = condition, 0, 0, 0
        self.whole = False

    def search(self, back: bool = False) -> None:
        """Move to the next row, after or before this one, with the text in any column."""
        if not self.find or not self.total:
            return
        # Column by column, as the cursor lands on the one that matched.
        has = [f"contains(lower({ident(c.name)}::VARCHAR), lower($1))" for c in self.columns]
        which = " ".join(f"WHEN {h} THEN {i}" for i, h in enumerate(has))
        rows = run_query(self.ds, f"""
            SELECT _dv_at, CASE {which} END AS _dv_col FROM (
                SELECT *, row_number() OVER ({self.order()}) - 1 AS _dv_at FROM data)
            WHERE {' OR '.join(has)}
            ORDER BY _dv_at {'>=' if back else '<='} $2, _dv_at {'DESC' if back else ''}
            LIMIT 1""",
                         [self.find, self.row]).rows
        if not rows:
            self.message = f"Nothing contains {self.find!r}", True
            return
        self.row, self.col = rows[0]["_dv_at"], rows[0]["_dv_col"]

    # ── Charts ────────────────────────────────────────────────────────────────

    def choices(self, f: Field) -> list[str | None]:
        """The columns a field can take, the likeliest first."""
        fitting = [c for c in self.columns if f.kind.startswith("any") or _KIND.get(c.inferred_type)
                   == f.kind]
        if f.kind.startswith("any"):        # what repeats makes better groups than what does not
            fitting.sort(key=lambda c: not (2 <= c.unique <= 30 and c.unique < self.total
                                            and _KIND.get(c.inferred_type) is None))
            if f.kind != "any":
                fitting.sort(key=lambda c: _KIND.get(c.inferred_type) != "date")
        elif f.kind == "number":    # measures before counters and identifiers
            fitting.sort(key=lambda c: c.unique == self.total and c.inferred_type == "integer")
        names: list[str | None] = [c.name for c in fitting]
        return [*names, None] if f.optional else names

    def value(self, chart: int, i: int) -> str | None:
        fields = CHARTS[chart][2]
        options = self.choices(fields[i])
        if (chart, i) in self.picked and self.picked[chart, i] in options:
            return self.picked[chart, i]
        # Two fields that take the same columns start on different ones.
        used = [self.value(chart, k) for k in range(i) if fields[k].kind[:3] == fields[i].kind[:3]]
        return next((o for o in options if o not in used), options[0] if options else None)

    def cycle(self, i: int, step: int) -> None:
        fields = CHARTS[self.chart][2]
        if i < len(fields) and (options := self.choices(fields[i])):
            now = options.index(self.value(self.chart, i))
            self.picked[self.chart, i] = options[(now + step) % len(options)]
            self.scroll = 0

    def chart_command(self) -> list[str] | None:
        """The dv command for the chart as set up, or None without the columns it needs."""
        _, command, fields = CHARTS[self.chart]
        plain, flags = [], []
        for i, f in enumerate(fields):
            value = self.value(self.chart, i)
            if value is None and not f.optional:
                return None
            if value is not None:
                (flags if f.flag else plain).extend([f.flag, value] if f.flag else [value])
        # A name that starts with a dash would be taken for an option.
        guard = ["--"] if any(p.startswith("-") for p in plain) else []
        return [*command, *flags, *guard, *plain]

    def show_column(self, grouped: bool) -> None:
        """Chart the column under the cursor in the way that suits what it holds."""
        kind = _KIND.get(self.columns[self.col].inferred_type)
        want = ("group-by" if grouped else
                {"number": "hist", "date": "calendar"}.get(kind, "bar"))
        self.chart = next(i for i, c in enumerate(CHARTS) if c[1] == [want])
        self.picked[self.chart, 0] = self.columns[self.col].name
        self.tab, self.scroll = CHART, 0

    # ── Commands ──────────────────────────────────────────────────────────────

    def output(self, argv: list[str], width: int, extra: tuple[str, ...] = ()) -> list[str]:
        """What a dv command prints at this width, kept until the data changes."""
        key = (*argv, *extra, width)
        if key not in self.outputs:
            # Options go straight after the command, ahead of any `--`.
            self.outputs[key] = self.execute([argv[0], *extra, *argv[1:]], width)
        return self.outputs[key]

    def execute(self, argv: list[str], width: int) -> list[str]:
        """Run a command against the loaded data. Whatever goes wrong becomes its output."""
        command = self.group.commands[argv[0]]
        failed = None
        usual, console.width = console._width, width
        try:
            with console.capture() as printed, err_console.capture() as warned:
                try:
                    command.invoke(command.make_context(argv[0], list(argv[1:])))
                except (Exception, SystemExit) as e:      # one bad command must not end the session
                    if getattr(e, "exit_code", getattr(e, "code", 1)) not in (0, None):
                        failed = e
        finally:
            console._width = usual          # None follows the terminal
        lines = (warned.get() + printed.get()).split("\n")
        if failed is not None:
            lines += ["", *(paint(f"  {clean(part)}", hue.named["red"] if i == 0 else hue.grey)
                            for i, part in enumerate(explain(failed)))]
        while lines and not lines[-1].strip():
            lines.pop()
        return lines

    def submit(self, prompt: Prompt) -> None:
        text = prompt.text.strip()
        past = self.history[prompt.kind]
        if text and (not past or past[-1] != text):
            past.append(text)
        if prompt.kind == "filter":
            self.refilter(text)
        elif prompt.kind == "find":
            self.find = text
            self.search()
        elif text:
            self.command(text)

    def command(self, text: str) -> None:
        """Run what was typed after `:`: a dv command if it starts with one, otherwise SQL."""
        name = text.split()[0]
        argv = shlex.split(text) if name in self.group.commands else ["query", "--", text]
        if name == "tui":
            raise DvError("This is the tui already")
        if "--3d" in argv:
            self.explore(argv)
            return
        if name == "themes" and len(argv) > 1:
            self.wear(argv[1])
            return
        self.ran, self.tab, self.scroll = argv, QUERY, 0
        self.whole = self.helping = False
        self.outputs.pop((*argv, self.inner), None)         # typed again means run again
        self.output(argv, self.inner)
        if argv[0] == "query" and not re.match(r"(?i)\s*(select|with|from|describe|show)\b", text):
            kept = self.outputs         # it may have changed the data, but not its own output
            self.load()
            self.outputs = {k: v for k, v in kept.items() if k[:-1] == tuple(argv)}

    def wear(self, name: str) -> None:
        """Switch theme here and for later runs."""
        command = self.group.commands["themes"]
        with console.capture(), err_console.capture():
            command.invoke(command.make_context("themes", [name]))
        self.outputs.clear()            # drawn in the colours before
        kept = config().theme
        self.message = (f"Theme: {theme.THEME}"
                        + (f" (next time {config().path} picks {kept})" if kept else ""), False)

    def explore(self, argv: list[str]) -> None:
        """The 3D view takes the whole screen and gives it back."""
        self.screen.close()
        try:
            command = self.group.commands[argv[0]]
            command.invoke(command.make_context(argv[0], list(argv[1:])))
        finally:
            self.screen.open()

    # ── Drawing ───────────────────────────────────────────────────────────────

    @property
    def body(self) -> int:
        """Rows between the heading and the status line and keys below."""
        return max(1, self.height - self.above - 2)

    @property
    def above(self) -> int:
        """Rows of heading; a short terminal goes without two of the lines."""
        return 5 if self.height >= 18 else 3

    @property
    def inner(self) -> int:
        """Columns inside the frame."""
        return max(1, self.width - 2)

    def cells(self, parts: list[tuple], ending: str = "") -> tuple[str, set[int]]:
        """Boxes side by side, each (text, colour, background, bold), and where the walls are."""
        bar = paint("│", hue.line)
        line, x, walls = bar, 1, set()
        for text, *look in parts:
            room = self.width - 1 - x
            if room < 1:
                break
            text = fit(text, min(cell_len(text), room))
            line += paint(text, *look)
            x += cell_len(text)
            if x < self.width - 1:
                walls.add(x)
                line += bar
                x += 1
        room = self.width - 1 - x
        ending = ending if cell_len(ending) <= room else ""
        return line + paint(" " * (room - cell_len(ending)) + ending, hue.line) + bar, walls

    def across(self, ends: str, up: set[int], down: set[int]) -> str:
        """A line of the frame, joined to the walls above and below it."""
        middle = "".join("┼" if x in up and x in down else "┴" if x in up else
                         "┬" if x in down else "─" for x in range(1, self.width - 1))
        return paint(ends[0] + middle + ends[1], hue.line)

    def heading(self) -> list[str]:
        rows = (f" {self.total:,} ROW{'S' * (self.total != 1)}  "
                f"{len(self.columns)} COLUMN{'S' * (len(self.columns) != 1)} ")
        parts = [(f" DV//{clean(self.ds.path.name)} ", hue.accent, None, True), (rows, hue.paper)]
        condition = " AND ".join(c for c in (self.base, self.filter) if c)
        if condition:
            parts.append((f" FILTER: {clean(condition)} ", on(hue.accent), hue.accent))
        title, walls = self.cells(parts, "" if charset().name == "ascii" else "‹‹‹  ‹‹‹  ‹‹‹ ")
        tabs, x = [], 1
        for i, name in enumerate(TABS):
            label = f" {i + 1} {name.upper()} "
            here = i == self.tab
            tabs.append((label, on(hue.accent) if here else hue.paper,
                         hue.accent if here else None, here))
            self.spots.append((self.above - 2, x, x + len(label), "tab", i))
            x += len(label) + 1
        choice, stops = self.cells(tabs)
        lines = [self.across("┌┐", set(), walls), title, self.across("├┤", walls, stops), choice,
                 self.across("├┤", stops, self.split)]
        return lines if self.above == 5 else [title, choice, lines[-1]]

    @property
    def split(self) -> set[int]:
        """Where the wall beside the chart list stands."""
        shown = self.tab == CHART and not self.helping and self.inner > _SIDE
        return {_SIDE - 1} if shown else set()

    def status(self) -> str:
        """The bottom of the frame, with the cursor's place set into it."""
        readout = ""
        if self.tab == TABLE and not self.helping and self.total and self.columns:
            c = self.columns[self.col]
            readout = (f" ROW {self.row + 1:,}/{self.total:,}  {clean(c.name)}: "
                       f"{c.inferred_type.upper()} ")
        readout = fit(readout, min(cell_len(readout), max(0, self.width - 4)))
        end = "═╛" if readout else "╛"
        lead = "".join("╧" if x in self.split else "═" for x in
                       range(1, self.width - cell_len(readout) - len(end)))
        return (paint("╘" + lead, hue.line) + paint(readout, hue.accent, None, True)
                + paint(end, hue.line))

    def footer(self) -> str:
        if self.prompt:
            p = self.prompt
            label = f" {p.label} "
            room = max(1, self.width - len(label) - 2)
            start = max(0, p.at - room + 1)
            text = clean(p.text) + " "
            return clip(paint(label, on(hue.accent), hue.accent, True) + " " + paint(
                text[start:p.at], hue.paper) + paint(text[p.at], hue.night, hue.paper)
                + paint(text[p.at + 1:start + room], hue.paper), self.width)
        if self.message:
            return self.notice()
        keys = {TABLE: [("s", "sort"), ("/", "find"), ("=", "keep value"), ("c", "chart"),
                        ("g", "group"), ("enter", "row")],
                CHART: [("↑↓" if charset().name != "ascii" else "up/down", "chart"),
                        ("←→" if charset().name != "ascii" else "left/right", "column"),
                        ("[ ]", "second column")]}.get(self.tab, [])
        if self.whole:
            keys = [("esc", "back")]
        always = [("f", "filter"), *([("x", "clear")] if self.filter else []),
                  (":", "SQL or command"), ("?", "help"), ("q", "quit")]
        while keys and sum(len(k) + len(does) + 4 for k, does in keys + always) > self.width + 2:
            keys.pop()
        keys += always
        return clip(" " + "   ".join(f"{paint(k, hue.accent, None, True)} {paint(does, hue.grey)}"
                                     for k, does in keys), self.width)

    def notice(self) -> str:
        text, bad = self.message
        return clip(paint(f" {clean(text)}", hue.named["red" if bad else "green"], None, True),
                    self.width)

    def draw_table(self) -> list[str]:
        space = self.body - 1
        self.top = max(self.row - space + 1, min(self.top, self.row))
        self.top = max(0, min(self.top, self.total - space))
        rows = [self.at(r) for r in range(self.top, min(self.total, self.top + space))]
        empty = charset().emdash
        shown = [[empty if row[c.name] is None else clean(row[c.name]) for c in self.columns]
                 for row in rows]
        mark = {c.name: "" for c in self.columns}
        if self.sort:
            mark[self.sort[0]] = " " + (charset().trend_down if self.sort[1]
                                        else charset().trend_up)
        titles = [clean(c.name) + mark[c.name] for c in self.columns]
        wide = [min(_WIDEST, max(cell_len(titles[i]), 3, *(cell_len(s[i]) for s in shown)))
                if shown else max(3, cell_len(titles[i])) for i in range(len(titles))]
        gutter = len(f"{self.total:,}") + 2

        def last(left: int) -> int:
            """One past the final column that fits, at least one after `left`."""
            used, end = gutter, left
            while end < len(wide) and (end == left or used + wide[end] + 2 <= self.inner):
                used += wide[end] + 2
                end += 1
            return end

        self.left = min(self.left, self.col)
        while last(self.left) <= self.col:
            self.left += 1
        view = range(self.left, last(self.left))

        head = [" " * gutter]
        x = gutter
        for i in view:
            kind = _KIND.get(self.columns[i].inferred_type, "text")
            head.append(paint(" " + fit(titles[i], wide[i], kind == "number") + " ",
                              hue.named[_KIND_COLOUR[kind]], hue.bar, i == self.col))
            self.spots.append((self.above, x, x + wide[i] + 2, "head", i))
            x += wide[i] + 2
        lines = ["".join(head)]
        for k, values in enumerate(shown):
            r = self.top + k
            here = r == self.row
            line = [paint(f"{r + 1:,}".rjust(gutter - 1) + " ", hue.paper if here else hue.grey)]
            x = gutter
            for i in view:
                kind = _KIND.get(self.columns[i].inferred_type, "text")
                text = " " + fit(values[i], wide[i], kind == "number") + " "
                if here and i == self.col:
                    line.append(paint(text, on(hue.accent), hue.accent, True))
                else:
                    found = self.find and self.find.lower() in values[i].lower()
                    fore = (hue.glow if found else
                            hue.grey if rows[k][self.columns[i].name] is None else
                            hue.paper if here or kind == "text" else
                            mix(hue.named[_KIND_COLOUR[kind]], hue.paper, .4))
                    line.append(paint(text, fore,
                                      hue.found if found else hue.bar if here else None))
                self.spots.append((self.above + 1 + k, x, x + wide[i] + 2, "cell",
                                   r * len(titles) + i))
                x += wide[i] + 2
            lines.append("".join(line))
        if not shown:
            lines += ["", paint("  No rows" + (" match the filter; x clears it."
                                               if self.filter else "."), hue.grey)]
        return lines

    def draw_row(self) -> list[str]:
        """Every column of one row, long values in full."""
        row = self.at(self.row)
        label = min(30, max(cell_len(clean(c.name)) for c in self.columns))
        room = max(10, self.inner - label - 5)
        lines = ["", paint(f"  Row {self.row + 1:,} of {self.total:,}", hue.paper, None, True), ""]
        for c in self.columns:
            value = row[c.name]
            name = fit(clean(c.name), label)
            for part in str(charset().emdash if value is None else value).split("\n"):
                part = clean(part)
                while True:
                    piece = set_cell_size(part, room).rstrip() if cell_len(part) > room else part
                    lines.append(f"  {paint(name, hue.accent)}  {paint(piece, hue.paper)}")
                    name, part = " " * label, part[len(piece):].lstrip()
                    if not part or not piece:
                        break
        return lines

    def draw_chart(self) -> list[str]:
        side = []
        for i, (name, *_) in enumerate(CHARTS):
            here = i == self.chart
            lead = charset().h * (_SIDE - len(name) - 5)
            back = hue.accent if here else None
            side.append(paint(f" {lead} ", on(hue.accent) if here else hue.line, back)
                        + paint(f"{name.upper()} ", on(hue.accent) if here else hue.paper,
                                back, here))
            self.spots.append((self.above + i, 0, _SIDE - 2, "chart", i))
        side.append("")
        for i, f in enumerate(CHARTS[self.chart][2]):
            value = self.value(self.chart, i)
            side.append("  " + paint(f"{f.name}: ", hue.grey)
                        + paint(clean(value) if value else "-", hue.named["yellow"]))
            self.spots.append((self.above + len(side) - 1, 0, _SIDE - 2, "field", i))
        room = self.inner - _SIDE
        argv = self.chart_command()
        if argv is None:
            needs = " and ".join(f"a {f.kind} column" for i, f in enumerate(CHARTS[self.chart][2])
                                 if not f.optional and self.value(self.chart, i) is None)
            lines = ["", paint(f"  This chart needs {needs}, and the file has none.", hue.grey)]
        elif "--3d" in argv:
            lines = ["", paint("  Press enter to open the 3D graph; q comes back here.", hue.paper)]
        else:
            around = _FRAMED.get(argv[0])
            extra = ("--height", str(max(8, self.body - around))) if around else ()
            lines = self.output(argv, room, extra)
        if argv:
            typed = shlex.join(["dv", str(self.ds.path), *argv])
            lines = [paint(f"  {clean(typed)}", hue.grey), *lines]
        lines = self.scrolled(lines)
        edge = paint("│", hue.line) + " "
        return [clip(side[i] if i < len(side) else "", _SIDE - 2) + edge
                + (lines[i] if i < len(lines) else "") for i in range(self.body)]

    def scrolled(self, lines: list[str]) -> list[str]:
        self.scroll = max(0, min(self.scroll, len(lines) - self.body))
        return lines[self.scroll:self.scroll + self.body]

    def draw(self) -> list[str]:
        self.spots = []
        head = self.heading()
        outside, rows = len(self.spots), []
        if self.helping:
            rows += self.scrolled([paint(x, hue.paper) if x.startswith("    ") else
                                   paint(x, hue.accent, None, True) for x in HELP.split("\n")])
        elif self.tab == TABLE:
            rows += self.scrolled(self.draw_row()) if self.whole else self.draw_table()
        elif self.tab == CHART:
            rows += self.draw_chart()
        elif self.tab == QUERY and self.ran is None:
            rows += ["", paint("  Press : and type SQL, with the file as `data`, "
                               "or any dv command.", hue.paper), "",
                     paint("    select * from data limit 20", hue.grey),
                     paint("    hist amount --bins 20", hue.grey)]
        else:
            argv = self.ran if self.tab == QUERY else [TABS[self.tab].lower()]
            rows += self.scrolled(self.output(argv, self.inner))
        # What was drawn inside sits one column in, behind the frame.
        self.spots[outside:] = [(y, a + 1, b + 1, what, n)
                                for y, a, b, what, n in self.spots[outside:]]
        wall = paint("│", hue.line)
        rows = rows[:self.body] + [""] * (self.body - len(rows))
        rows = [*head, *(wall + clip(r, self.inner) + wall for r in rows)][:self.height - 2]
        rows.append(self.notice() if self.prompt and self.message else self.status())
        rows.append(self.footer())
        if charset().name == "ascii":
            rows = [r.translate(_PLAIN) for r in rows]
        return [backdrop(clip(r, self.width), i) for i, r in enumerate(rows)]

    # ── Input ─────────────────────────────────────────────────────────────────

    def handle(self, event: Event) -> bool:
        """Act on a key or the mouse. False once it is time to quit."""
        self.message = None
        if isinstance(event, tuple):
            self.mouse(*event)
        elif self.prompt:
            self.type(event)
        elif event == "q":
            return False
        else:
            self.press(event)
        return True

    def type(self, key: str) -> None:
        p = self.prompt
        past = self.history[p.kind]
        if key == "esc":
            self.prompt = None
        elif key == "\r":
            self.prompt = None
            try:
                self.submit(p)
            except Exception:
                self.prompt = p             # to be corrected, with the reason above it
                raise
        elif key in ("up", "down"):
            p.past = max(0, min(len(past), p.past + (1 if key == "up" else -1)))
            p.text = past[-p.past] if p.past else ""
            p.at = len(p.text)
        elif key == "\t":
            self.complete(p)
        else:
            p.key(key)

    def complete(self, p: Prompt) -> None:
        """Finish the word before the cursor, as far as the names that fit agree."""
        word = re.search(r"[\w-]*$", p.text[:p.at])[0]
        names = [c.name for c in self.columns]
        if p.kind == "run" and word == p.text[:p.at]:
            names += self.group.commands
        fitting = [n for n in names if n.lower().startswith(word.lower())] if word else []
        if not fitting:
            return
        first = fitting[0]
        same = next((i for i in range(len(first)) if any(
            n[:i + 1].lower() != first[:i + 1].lower() for n in fitting)), len(first))
        done = first[:max(same, len(word))] if len(fitting) > 1 else first
        start = p.at - len(word)
        p.text, p.at = p.text[:start] + done + p.text[p.at:], start + len(done)
        if len(fitting) > 1:
            self.message = "   ".join(fitting[:12]), False

    def ask(self, kind: str, label: str, text: str = "") -> None:
        self.prompt = Prompt(kind, label, text)

    def turn_to(self, tab: int) -> None:
        self.tab, self.scroll, self.whole, self.helping = tab % len(TABS), 0, False, False

    def press(self, key: str) -> None:
        page = max(1, self.body - 2)
        if key == "esc":
            self.whole = self.helping = False
        elif key == "?":
            self.helping, self.scroll = not self.helping, 0
        elif key in ("\t", "back"):
            self.turn_to(self.tab + (1 if key == "\t" else -1))
        elif key in "12345" and len(key) == 1:
            self.turn_to(int(key) - 1)
        elif key == "f":
            self.ask("filter", "filter", self.filter)
        elif key == ":":
            self.ask("run", ":")
        elif key == "x":
            if self.filter:
                self.refilter("")
        elif key == "t":
            names = [*theme.available()]
            now = names.index(theme.THEME) if theme.THEME in names else -1
            self.wear(names[(now + 1) % len(names)])
        elif key == "r":
            at = self.row
            self.refilter(self.filter)
            self.row = max(0, min(at, self.total - 1))
            self.message = f"Read again: {self.total:,} rows", False
        elif key in ("pageup", "pagedown") and (self.tab != TABLE or self.whole or self.helping):
            self.scroll += page if key == "pagedown" else -page
        elif self.helping or self.whole or self.tab not in (TABLE, CHART):
            if key == "\r" and self.whole:
                self.whole = False
            self.scroll += {"down": 1, "up": -1, "j": 1, "k": -1, "home": -10**9,
                            "end": 10**9}.get(key, 0)
        elif self.tab == CHART:
            self.press_chart(key)
        else:
            self.press_table(key, page)

    def press_chart(self, key: str) -> None:
        if key in ("up", "down", "k", "j"):
            step = 1 if key in ("down", "j") else -1
            self.chart, self.scroll = (self.chart + step) % len(CHARTS), 0
        elif key in ("left", "right"):
            self.cycle(0, 1 if key == "right" else -1)
        elif key in ("[", "]"):
            self.cycle(1, 1 if key == "]" else -1)
        elif key == "\r" and (argv := self.chart_command()) and "--3d" in argv:
            self.explore(argv)

    def press_table(self, key: str, page: int) -> None:
        moves = {"up": (-1, 0), "down": (1, 0), "left": (0, -1), "right": (0, 1),
                 "k": (-1, 0), "j": (1, 0), "h": (0, -1), "l": (0, 1),
                 "pageup": (-page, 0), "pagedown": (page, 0), " ": (page, 0),
                 "home": (-self.total, 0), "end": (self.total, 0),
                 "G": (self.total, 0)}
        if key in moves:
            down, across = moves[key]
            self.row = max(0, min(self.total - 1, self.row + down))
            self.col = max(0, min(len(self.columns) - 1, self.col + across))
        elif key == "/":
            self.ask("find", "find")
        elif not self.columns:
            return
        elif key == "s":
            self.sort_by(self.col)
        elif key in ("c", "g"):
            self.show_column(grouped=key == "g")
        elif key in ("n", "N"):
            self.search(back=key == "N")
        elif not self.total:
            return
        elif key == "\r":
            self.whole, self.scroll = True, 0
        elif key == "=":
            name = self.columns[self.col].name
            value = self.at(self.row)[name]
            test = f"{ident(name)} IS NULL" if value is None else (
                f"{ident(name)}::VARCHAR = {lit(self.as_text(name))}")
            self.refilter(f"{self.filter} AND {test}" if self.filter else test)

    def as_text(self, name: str) -> str:
        """The cell under the cursor as DuckDB writes it, which may not be as Python does."""
        return run_query(self.ds, f"SELECT {ident(name)}::VARCHAR AS v FROM data {self.order()} "
                         f"LIMIT 1 OFFSET {self.row}").rows[0]["v"]

    def sort_by(self, col: int) -> None:
        name = self.columns[col].name
        now = self.sort[1] if self.sort and self.sort[0] == name else None
        self.sort = (name, False) if now is None else (name, True) if now is False else None
        self.pages.clear()
        self.row = self.top = 0

    def mouse(self, what: str, x: int, y: int) -> None:
        if what in ("in", "out"):
            step = -3 if what == "in" else 3
            if self.tab == TABLE and not self.whole and not self.helping:
                self.row = max(0, min(self.total - 1, self.row + step))
            else:
                self.scroll += step
            return
        if what != "press" or self.prompt:
            return
        hit = next(((kind, n) for row, start, end, kind, n in self.spots
                    if row == y and start <= x < end), None)
        if hit is None:
            return
        kind, n = hit
        if kind == "tab":
            self.turn_to(n)
        elif kind == "head":
            self.col = n
            self.sort_by(n)
        elif kind == "cell":
            self.row, self.col = divmod(n, len(self.columns))
        elif kind == "chart":
            self.chart, self.scroll = n, 0
        elif kind == "field":
            self.cycle(n, 1)

    def attempt(self, action) -> object:
        """Do something that reads data; report what goes wrong and carry on."""
        try:
            return action()
        except Exception as e:      # shown on the screen, as it would hide a traceback
            self.message = ": ".join(explain(e)[:2]), True
            return True

    def run(self) -> None:
        self.screen = Screen()
        pending = b""
        try:
            while True:
                self.width, self.height = self.screen.measure()
                self.screen.show(self.draw())
                data = self.read(0.05 if pending else 0.5)      # wakes to notice a resize
                if not data and pending == b"\x1b":
                    found, pending = ["esc"], b""               # nothing followed: the key itself
                else:
                    found, pending = events(pending + data)
                for event in found:
                    if self.attempt(lambda event=event: self.handle(event)) is False:
                        return
        except KeyboardInterrupt:
            pass
        finally:
            self.screen.close()


def explain(e: BaseException) -> list[str]:
    """What went wrong, and what to do about it if that is known."""
    if isinstance(e, DvError):
        return [e.message, *([e.hint] if e.hint else [])]
    if isinstance(e, duckdb.Error):
        return [str(e).strip().splitlines()[0]]
    if hasattr(e, "format_message"):                # a mistyped option
        return [e.format_message()]
    return [f"{type(e).__name__}: {e}"]

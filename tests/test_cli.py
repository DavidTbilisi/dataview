"""End-to-end smoke tests: every registered command must run on real files.

These invoke the CLI the way a user does, so they catch failures unit tests on
the renderers cannot see - a command whose SQL is wrong, whose options collide,
or that never worked for a whole input format.

`test_every_command_is_covered` fails when a new command is added without a
case here, so the suite cannot silently fall behind the CLI.
"""

import re
import sqlite3
from pathlib import Path

import duckdb
import pytest
from rich.cells import cell_len
from rich.color import ColorSystem
from typer.testing import CliRunner

import dv.main  # noqa: F401  (registers all commands on the shared app)
from dv.app import app
from dv.core.detect import make_datasource
from dv.core.errors import DvError
from dv.core.schema import get_schema
from dv.render.theme import console

runner = CliRunner()

EXPENSES = "examples/expenses.csv"
MONEY    = "examples/money.csv"
TASKS    = "examples/tasks.csv"
BOOKS    = "examples/books.csv"
STUDY    = "examples/study.csv"
SESSIONS = "examples/sessions.csv"
LINKS    = "examples/links.csv"
MESSAGES = "examples/messages.csv"
FLOWS    = "examples/flows.csv"
SCORES   = "examples/scores.csv"
IDEAS    = "examples/ideas.csv"
JOURNEY  = "examples/journey.csv"
COMMITS  = "examples/commits.csv"
SHOP     = "examples/shop.db"
EXPENSES_ABS = str(Path(EXPENSES).resolve())

# (command name, argv after the input file). One entry per registered command.
CASES: list[tuple[str, str, list[str]]] = [
    # inspect
    ("schema",          EXPENSES, ["schema"]),
    ("head",            EXPENSES, ["head", "-n", "3"]),
    ("summary",         EXPENSES, ["summary"]),
    ("describe",        EXPENSES, ["describe"]),
    ("missing",         BOOKS,    ["missing"]),
    ("table",           EXPENSES, ["table", "--limit", "5", "--sort", "amount", "--desc"]),
    ("query",           EXPENSES, ["query", "SELECT category, sum(amount) t FROM data GROUP BY 1"]),
    ("report",          EXPENSES, ["report"]),
    # aggregate
    ("group-by",        EXPENSES, ["group-by", "category", "--sum", "amount", "--bar"]),
    ("pivot",           EXPENSES, ["pivot", "category", "date", "--sum", "amount"]),
    ("top",             EXPENSES, ["top", "category", "--by", "amount"]),
    # charts
    ("bar",             EXPENSES, ["bar", "category", "--sum", "amount"]),
    ("hist",            EXPENSES, ["hist", "amount", "--bins", "5"]),
    ("scatter",         STUDY,    ["scatter", "study_hours", "score"]),
    ("spark",           EXPENSES, ["spark", "amount", "--by", "date"]),
    ("composition",     EXPENSES, ["composition", "category", "--sum", "amount"]),
    ("box",             EXPENSES, ["box", "amount"]),
    ("outliers",        EXPENSES, ["outliers", "amount"]),
    ("heatmap",         EXPENSES, ["heatmap", "category", "method"]),
    ("city",            EXPENSES, ["city", "category", "date", "--sum", "amount"]),
    ("timeline",        TASKS,    ["timeline", "--start", "start", "--end", "end",
                                   "--label", "task"]),
    ("gantt",           TASKS,    ["gantt", "--start", "start", "--end", "end", "--label", "task",
                                   "--status", "status", "--progress", "progress"]),
    ("tree",            BOOKS,    ["tree", "--path", "category/status/title"]),
    ("graph",           LINKS,    ["graph"]),
    ("sequence",        MESSAGES, ["sequence", "--label", "message"]),
    ("kanban",          TASKS,    ["kanban", "status", "--label", "task"]),
    ("sankey",          FLOWS,    ["sankey", "--sum", "amount"]),
    ("treemap",         BOOKS,    ["treemap", "category", "title", "--sum", "pages"]),
    ("radar",           SCORES,   ["radar", "student", "math", "physics", "history", "art",
                                   "music"]),
    ("quadrant",        IDEAS,    ["quadrant", "effort", "value", "--label", "idea"]),
    ("journey",         JOURNEY,  ["journey", "--section", "section", "--who", "who"]),
    ("gitgraph",        COMMITS,  ["gitgraph", "--label", "message", "--refs", "refs"]),
    ("er",              SHOP,     ["er"]),
    ("calendar",        EXPENSES, ["calendar", "--date", "date", "--value", "amount"]),
    # timeseries
    ("time-summary",    EXPENSES, ["time-summary", "--date", "date"]),
    ("time",            EXPENSES, ["time", "--date", "date", "--by", "month", "--sum", "amount"]),
    ("by-hour",         SESSIONS, ["by-hour", "--date", "start"]),
    ("streak",          EXPENSES, ["streak", "--date", "date"]),
    ("gaps",            EXPENSES, ["gaps", "--date", "date"]),
    ("compare-periods", EXPENSES, ["compare-periods", "--date", "date", "--value", "amount",
                                   "--period", "month"]),
    ("weekmap",         EXPENSES, ["weekmap", "--date", "date", "--value", "amount"]),
    ("rolling",         EXPENSES, ["rolling", "--date", "date", "--value", "amount",
                                   "--window", "7"]),
    ("cumulative",      EXPENSES, ["cumulative", "--date", "date", "--value", "amount"]),
    ("duration",        TASKS,    ["duration", "--start", "start", "--end", "end"]),
    ("before-after",    EXPENSES, ["before-after", "--date", "date", "--value", "amount",
                                   "--cutoff", "2026-06-15"]),
    ("countdown",       TASKS,    ["countdown", "--date", "end", "--label", "task"]),
    ("sessions",        SESSIONS, ["sessions"]),
    # money
    ("money-summary",   MONEY,    ["money-summary"]),
    ("expenses-by",     MONEY,    ["expenses-by", "category"]),
    ("income-expense",  MONEY,    ["income-expense"]),
    ("largest",         MONEY,    ["largest", "--n", "5"]),
    ("budget",          MONEY,    ["budget", "category", "--budget", "examples/budget.yml"]),
    ("burn-rate",       MONEY,    ["burn-rate", "--month", "2026-06", "--budget", "1500"]),
    ("subscriptions",   MONEY,    ["subscriptions", "--min-months", "2"]),
    ("money-report",    MONEY,    ["money-report", "--month", "2026-06"]),
    ("drill",           MONEY,    ["drill", "food", "--limit", "3"]),
    ("spend-by-weekday", MONEY,   ["spend-by-weekday"]),
    ("note-analysis",   MONEY,    ["note-analysis"]),
    ("forecast",        MONEY,    ["forecast"]),
    ("fixed-variable",  MONEY,    ["fixed-variable"]),
    # compare and export
    ("diff",            EXPENSES, ["diff", MONEY, "--key", "date"]),
    ("alias",           EXPENSES, ["alias", "money"]),
    ("themes",          EXPENSES, ["themes"]),
]


ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


class _Result:
    r"""A CliRunner result whose `.output` carries no ANSI styling.

    Rich emits colour whenever the environment asks for it - a FORCE_COLOR in
    the shell is enough, so the same code that renders plain under CI renders
    styled on a developer's machine. Worse, the highlighter styles numbers
    *inside* a phrase, so "showing 5 of 44 rows" reaches the buffer as
    "showing \x1b[0m\x1b[1;2;36m5\x1b[0m\x1b[2m of ...". These assertions are
    about what the CLI says, not how it paints it, so styling is stripped once
    here rather than guessed at per assertion.
    """

    def __init__(self, result):
        self._result = result
        self.output = ANSI_RE.sub("", result.output)

    def __getattr__(self, name):
        return getattr(self._result, name)


def run(argv: list[str]):
    """Invoke the CLI, surfacing the real exception rather than a bare exit code."""
    result = runner.invoke(app, argv, catch_exceptions=True)
    if result.exit_code != 0:
        exc = result.exception
        raise AssertionError(
            f"dv {' '.join(argv)} exited {result.exit_code}\n"
            f"{type(exc).__name__ if exc else 'no exception'}: {exc}\n{result.output}"
        )
    return _Result(result)


@pytest.mark.parametrize("argv", [[f, *rest] for _, f, rest in CASES],
                         ids=[name for name, _, _ in CASES])
def test_command_runs(argv):
    assert run(argv).output.strip()


def test_every_command_is_covered():
    """Every command registered on the app has a smoke-test case."""
    registered = {c.name or c.callback.__name__ for c in app.registered_commands}
    covered = {name for name, _, _ in CASES} | {"export-md", "export-html",  # covered below
                                                "tui"}      # in test_tui.py
    assert registered == covered, (
        f"untested commands: {sorted(registered - covered)}; "
        f"stale cases: {sorted(covered - registered)}"
    )


def test_every_command_has_a_screenshot():
    """Fails for a new command until scripts/gen_screenshots.py is run."""
    gallery = Path("docs/gallery.md").read_text()
    shown = re.findall(r"!\[([\w-]+)\]\((.+?)\)", gallery)
    assert {name for name, _ in shown} == {name for name, _, _ in CASES} - {"alias"} | {"tui"}
    assert all((Path("docs") / svg).exists() for _, svg in shown)


def test_every_command_is_in_the_readme():
    """As `name` in a list of commands, or as it is typed: `dv themes`, `dv file tui`."""
    readme = Path("README.md").read_text()
    missing = [name for name, _, _ in CASES
               if f"`{name}`" not in readme and not re.search(rf"^dv .*\b{name}\b", readme, re.M)]
    assert not missing, missing


@pytest.mark.parametrize("cmd,ext", [("export-md", "md"), ("export-html", "html")])
def test_export_writes_file(tmp_path, cmd, ext):
    out = tmp_path / f"report.{ext}"
    run([EXPENSES, cmd, str(out)])
    assert out.stat().st_size > 0


@pytest.mark.parametrize("fmt", ["json", "ndjson", "parquet", "tsv"])
def test_other_formats_load(tmp_path, fmt):
    """Every documented file format reaches the same summary output."""
    src = tmp_path / f"data.{fmt if fmt != 'ndjson' else 'ndjson'}"
    duckdb.sql(
        f"COPY (SELECT * FROM read_csv_auto('{EXPENSES}')) TO '{src}' "
        + {"json": "(FORMAT JSON, ARRAY true)", "ndjson": "(FORMAT JSON)",
           "parquet": "(FORMAT PARQUET)", "tsv": "(HEADER, DELIMITER '\\t')"}[fmt]
    )
    assert "category" in run([str(src), "schema"]).output


def test_decimal_commas_read_as_numbers(tmp_path):
    """`1,5` is text to DuckDB until it is told that the comma is the decimal mark."""
    src = tmp_path / "eu.csv"
    src.write_text("name;amount\nx;1,5\ny;2,5\n")
    assert "No numeric columns" in run([str(src), "describe"]).output
    assert "amount" in run(["--decimal", ",", str(src), "describe"]).output

    (tmp_path / ".dv.yml").write_text('decimal: ","\n')
    assert "amount" in run([str(src), "describe"]).output
    assert "No numeric columns" in run(["--decimal", ".", str(src), "describe"]).output

    with pytest.raises(DvError, match="Unknown decimal mark"):
        runner.invoke(app, ["--decimal", ";", str(src), "describe"], catch_exceptions=False)


def _types(path, decimal: str | None = None) -> dict[str, str]:
    source = make_datasource(path, decimal=decimal)
    return {c.name: c.inferred_type for c in get_schema(source).columns}


def test_grouped_numbers_read_as_numbers(tmp_path):
    """1.234,56 is a number; 10.0.0.1 and 1.2.3 only look like one to DuckDB's `thousands`."""
    src = tmp_path / "eu.csv"
    src.write_text("ip;ver;amount;mixed;whole\n"
                   "10.0.0.1;1.2.3;1.234,56;12,5;1.000\n"
                   "192.168.1.1;2.0.1;-2.000,00;1.250,75;25.000\n")
    assert _types(src, ",") == {"ip": "text", "ver": "text", "amount": "float",
                                "mixed": "float", "whole": "float"}

    # The filter sees the numbers, and so does a command that only peeks at the file.
    out = run(["--decimal", ",", "--where", "amount > 1000", str(src), "head"]).output
    assert "10.0.0.1" in out and "192.168.1.1" not in out


def test_grouped_numbers_with_a_decimal_point(tmp_path):
    src = tmp_path / "us.csv"
    src.write_text('name,amount\nx,"1,234.56"\ny,"12.5"\n')
    assert _types(src)["amount"] == "text"
    assert _types(src, ".")["amount"] == "float"


def test_version_is_the_one_in_pyproject():
    import tomllib
    declared = tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
    assert run(["--version"]).output == f"dv {declared}\n"


def test_help_lists_every_command_under_a_heading():
    out = run(["--help"]).output
    assert out.index("Inspect and query") < out.index("Money analysis")
    assert "─ Commands ─" not in out            # Typer's heading for a command with no panel


def _make_sqlite(path, tables: dict[str, str]):
    conn = sqlite3.connect(path)
    for name, _ in tables.items():
        conn.execute(f"CREATE TABLE {name}(id INTEGER, label TEXT)")
        conn.execute(f"INSERT INTO {name} VALUES (1, '{name}-row')")
    conn.commit()
    conn.close()


def test_sqlite_single_table(tmp_path):
    """Regression: attached databases live in catalog 'src', not schema 'src'."""
    db = tmp_path / "one.db"
    _make_sqlite(db, {"only_table": ""})
    assert "label" in run([str(db), "schema"]).output


def test_duckdb_file(tmp_path):
    db = tmp_path / "one.duckdb"
    conn = duckdb.connect(str(db))
    conn.execute("CREATE TABLE t AS SELECT 1 AS id, 'x' AS label")
    conn.close()
    assert "label" in run([str(db), "schema"]).output


def test_sqlite_multi_table_requires_choice(tmp_path):
    db = tmp_path / "many.db"
    _make_sqlite(db, {"alpha": "", "zeta": ""})
    with pytest.raises(DvError, match="pick one with --table"):
        runner.invoke(app, [str(db), "schema"], catch_exceptions=False)


def test_sqlite_table_selection(tmp_path):
    db = tmp_path / "many.db"
    _make_sqlite(db, {"alpha": "", "zeta": ""})
    assert "alpha-row" in run(["--table", "alpha", str(db), "head"]).output


def test_sqlite_other_tables_stay_queryable(tmp_path):
    """Non-selected tables are registered too, so `query` can join across them."""
    db = tmp_path / "many.db"
    _make_sqlite(db, {"alpha": "", "zeta": ""})
    out = run(["--table", "alpha", str(db),
               "query", "SELECT z.label FROM data d JOIN zeta z ON d.id = z.id"]).output
    assert "zeta-row" in out


def test_unknown_table_name_suggests(tmp_path):
    db = tmp_path / "many.db"
    _make_sqlite(db, {"alpha": "", "zeta": ""})
    with pytest.raises(DvError) as exc:
        runner.invoke(app, ["--table", "alfa", str(db), "schema"], catch_exceptions=False)
    assert "alpha" in exc.value.hint


def test_drill_accepts_category_option():
    """--category names the value; --category-col names the column."""
    positional = run([MONEY, "drill", "food"]).output
    option     = run([MONEY, "drill", "--category", "food"]).output
    assert "food" in positional and positional == option


def test_drill_without_category_errors():
    with pytest.raises(DvError, match="No category given"):
        runner.invoke(app, [MONEY, "drill"], catch_exceptions=False)


@pytest.mark.parametrize("cmd", ["income-expense", "money-summary",
                                 "spend-by-weekday", "fixed-variable", "forecast"])
def test_money_commands_without_a_type_column(cmd):
    """A file with no income/expense column is all spending, not an error.

    expenses.csv has no `type`, and income-expense built its CASE WHEN over it
    unconditionally - so it died with a binder error on exactly the shape of
    file dv's own examples ship.
    """
    out = run([EXPENSES, cmd]).output
    assert out.strip() and "not found" not in out


# --- streamed reads -----------------------------------------------------------


def _registered_kind(argv) -> str:
    """Whether `data` ended up a VIEW or a BASE TABLE for this invocation."""
    import dv.app
    run(argv)
    conn = dv.app._source.connection
    return conn.execute(
        "SELECT table_type FROM information_schema.tables WHERE table_name = 'data'"
    ).fetchone()[0]


@pytest.mark.parametrize("argv", [
    [EXPENSES, "head", "-n", "3"],
    [EXPENSES, "table", "--limit", "5"],
    [EXPENSES, "query", "SELECT * FROM data"],
])
def test_peek_commands_use_a_view(argv):
    """A bounded read must not parse the whole file first."""
    assert _registered_kind(argv) == "VIEW"


@pytest.mark.parametrize("argv", [
    [EXPENSES, "summary"],
    [EXPENSES, "schema"],
    [EXPENSES, "bar", "category"],
    [EXPENSES, "query", "SELECT * FROM data", "--all"],
    # A sort reads every row anyway, and needs the table's row order to settle ties.
    [EXPENSES, "table", "--limit", "5", "--sort", "category"],
])
def test_scanning_commands_materialize(argv):
    """Anything that queries the source repeatedly still parses it once."""
    assert _registered_kind(argv) == "BASE TABLE"


def test_streamed_head_matches_materialized_head():
    """The view path returns the same rows as the table path."""
    streamed = run([EXPENSES, "head", "-n", "5"]).output
    materialized = run([EXPENSES, "query", "SELECT * FROM data LIMIT 5", "--all"]).output
    for value in ("food", "2026-01-03", "85.5"):
        assert value in streamed and value in materialized


def test_streamed_read_honours_where():
    out = run(["--where", "category = 'food'", EXPENSES, "table", "--limit", "50"]).output
    assert "food" in out and "transport" not in out


def test_streamed_read_on_attached_database(tmp_path):
    db = tmp_path / "one.db"
    _make_sqlite(db, {"only_table": ""})
    assert "only_table-row" in run([str(db), "head"]).output


def test_streamed_read_still_validates_columns():
    with pytest.raises(DvError, match="Unknown column"):
        runner.invoke(app, [EXPENSES, "table", "--sort", "amont"],
                      catch_exceptions=False)


# --- query row cap ------------------------------------------------------------


def test_query_caps_rows_and_says_so():
    """A bare select on a big file must not build a dict per row."""
    out = run([EXPENSES, "query", "SELECT * FROM data", "--limit", "5"]).output
    assert "showing 5 of 44 rows" in out


def test_query_under_the_cap_has_no_footer():
    out = run([EXPENSES, "query", "SELECT * FROM data LIMIT 3", "--limit", "50"]).output
    assert "showing" not in out


def test_query_all_disables_the_cap():
    out = run([EXPENSES, "query", "SELECT * FROM data", "--all"]).output
    assert "showing" not in out


def test_query_cap_reports_exact_total():
    out = run([EXPENSES, "query", "SELECT amount FROM data", "--limit", "2"]).output
    assert "of 44 rows" in out


def test_query_cap_survives_unwrappable_sql():
    """The total is unknown for statements that cannot be a subquery; the cap holds."""
    out = run([EXPENSES, "query", "SELECT * FROM data ORDER BY amount", "--limit", "4"]).output
    assert "showing 4" in out


def test_query_cap_respects_config_default(tmp_path, monkeypatch):
    (tmp_path / ".dv.yml").write_text("default_limit: 3\n")
    monkeypatch.chdir(tmp_path)
    out = run([EXPENSES_ABS, "query", "SELECT * FROM data"]).output
    assert "showing 3 of 44 rows" in out


# --- global --where -----------------------------------------------------------


def test_where_filters_every_command():
    """The filter is applied while `data` loads, so commands need not know it."""
    full     = run([EXPENSES, "summary"]).output
    filtered = run(["--where", "amount > 30", EXPENSES, "summary"]).output
    assert "rows" in full and "rows" in filtered
    assert full != filtered


def test_where_reaches_charts():
    """A chart command sees the filtered rows, not just `table`."""
    out = run(["--where", "category = 'food'", EXPENSES, "bar", "category"]).output
    assert "food" in out
    assert "transport" not in out


def test_where_reaches_raw_query():
    unfiltered = run([EXPENSES, "query", "SELECT count(*) AS n FROM data"]).output
    filtered   = run(["--where", "amount > 30", EXPENSES,
                      "query", "SELECT count(*) AS n FROM data"]).output
    assert unfiltered != filtered


def test_where_composes_with_table_where():
    """The global filter and `table --where` narrow together, not one or the other."""
    out = run(["--where", "amount > 10", EXPENSES,
               "table", "--where", "category = 'food'", "--limit", "50"]).output
    assert "food" in out
    assert "transport" not in out


def test_where_matching_nothing_is_not_an_error():
    assert "0" in run(["--where", "amount > 99999", EXPENSES, "summary"]).output


def test_where_matching_nothing_renders_empty_chart():
    assert "No data" in run(["--where", "amount > 99999", EXPENSES,
                             "bar", "category"]).output


def test_bad_where_names_the_flag():
    with pytest.raises(DvError) as exc:
        runner.invoke(app, ["--where", "amont > 10", EXPENSES, "summary"],
                      catch_exceptions=False)
    assert "--where" in exc.value.message


def test_where_short_flag():
    assert run(["-w", "amount > 30", EXPENSES, "summary"]).output


def test_where_on_attached_database(tmp_path):
    db = tmp_path / "one.db"
    _make_sqlite(db, {"only_table": ""})
    assert "0" in run(["--where", "id > 99", str(db), "summary"]).output


def test_export_records_the_filter(tmp_path):
    """A saved report must not look unfiltered."""
    out = tmp_path / "report.md"
    run(["--where", "amount > 30", EXPENSES, "export-md", str(out)])
    assert "amount > 30" in out.read_text()


def test_export_html_escapes_the_filter(tmp_path):
    out = tmp_path / "report.html"
    run(["--where", "amount > 30", EXPENSES, "export-html", str(out)])
    assert "amount &gt; 30" in out.read_text()


def test_unknown_column_suggests_close_match():
    with pytest.raises(DvError, match=r"categry|Did you mean"):
        runner.invoke(app, [EXPENSES, "bar", "categry"], catch_exceptions=False)


# A column name and a category value that are also HTML and Markdown syntax.
# Both come straight out of the file, so both reach the report unfiltered.
_HOSTILE = (
    "date,<script>alert(1)</script>,a|b,amount\n"
    "2026-06-01,<b>bold</b>,1,10\n"
    "2026-06-02,plain,2,20\n"
)


def test_export_html_escapes_data_from_the_file(tmp_path):
    """A column or a value is data, never markup - the report is opened in a browser."""
    src = tmp_path / "hostile.csv"
    src.write_text(_HOSTILE)
    out = tmp_path / "report.html"
    run([str(src), "export-html", str(out)])
    html = out.read_text()

    assert "<script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<b>bold</b>" not in html
    assert "&lt;b&gt;bold&lt;/b&gt;" in html


def test_export_md_keeps_the_table_intact(tmp_path):
    """A pipe in a column name would otherwise split the cell and shear the table."""
    src = tmp_path / "hostile.csv"
    src.write_text(_HOSTILE)
    out = tmp_path / "report.md"
    run([str(src), "export-md", str(out)])

    schema_rows = [
        line for line in out.read_text().splitlines()
        if line.startswith("|") and "---" not in line
    ]
    # Every row of both tables has the same cell count as its header.
    widths = {line.count("|") - line.count(r"\|") for line in schema_rows}
    assert widths == {5, 7}, widths


# ── Column names in any case ──────────────────────────────────────────────────

# A database has no header line to rewrite.
_TEXT_CASES = [c for c in CASES if c[1] != SHOP]


@pytest.mark.parametrize(("name", "path", "argv"), _TEXT_CASES, ids=[c[0] for c in _TEXT_CASES])
def test_column_names_match_in_any_case(tmp_path, name, path, argv):
    """A file headed `Category` answers to `category`, with identical numbers."""
    header, rest = Path(path).read_text().split("\n", 1)
    src = tmp_path / Path(path).name
    src.write_text(header.upper() + "\n" + rest)
    argv = [str(tmp_path / "out") if name.startswith("export") else a for a in argv]
    got = run([str(src), *argv]).output.lower()
    want = run([path, *argv]).output.lower()
    assert sorted(re.findall(r"\d[\d,.]*", got)) == sorted(re.findall(r"\d[\d,.]*", want))


def test_diff_matches_columns_across_case(tmp_path):
    other = tmp_path / "upper.csv"
    (tmp_path / "a.csv").write_text("id,qty\n1,5\n2,6\n")
    other.write_text("ID,QTY\n1,5\n2,7\n")
    text = run([str(tmp_path / "a.csv"), "diff", str(other), "--key", "Id"]).output
    assert re.search(r"Changed:\s+1", text), text


def _diff(tmp_path, first: str, second: str, *more: str):
    (tmp_path / "a.csv").write_text(first)
    (tmp_path / "b.csv").write_text(second)
    return run([*more, str(tmp_path / "a.csv"), "diff", str(tmp_path / "b.csv"), "--key", "id"])


def test_diff_reads_5_and_5_point_0_as_one_number(tmp_path):
    """One 6.5 makes the second file's column decimals, and every row of it differ as text."""
    text = _diff(tmp_path, "id,qty\n1,5\n2,6\n", "id,qty\n1,5\n2,6.5\n").output
    assert re.search(r"Changed:\s+1\b", text), text
    assert "6.5" in text


def test_diff_still_tells_text_apart(tmp_path):
    text = _diff(tmp_path, "id,code\n1,a5\n2,b7\n", "id,code\n1,a5.0\n2,b7\n").output
    assert re.search(r"Changed:\s+1\b", text), text


def test_diff_says_when_the_key_repeats(tmp_path):
    """Rows are matched one to one, so of two with a key only the last is compared."""
    result = _diff(tmp_path, "id,qty\n1,10\n1,20\n", "id,qty\n1,99\n1,20\n2,5\n2,6\n")
    assert re.search(r"Changed:\s+0\b", result.output), result.output
    said = ANSI_RE.sub("", result.stderr)
    assert "a.csv has 1 rows whose id a later row has too" in said
    assert "b.csv has 2 rows" in said


def test_diff_names_a_column_only_one_file_has(tmp_path):
    """Once, rather than not at all for a new one and on every row for one that went."""
    text = _diff(tmp_path, "id,qty,old\n1,5,x\n2,6,y\n", "id,qty,extra\n1,5,p\n2,6,q\n").output
    assert re.search(r"New columns:\s+extra", text), text
    assert re.search(r"Gone columns:\s+old", text), text
    assert re.search(r"Changed:\s+0\b", text), text


def test_diff_filters_both_files(tmp_path):
    text = _diff(tmp_path, "id,qty\n1,5\n2,6\n", "id,qty\n1,7\n2,8\n3,9\n",
                 "--where", "id > 1").output
    assert re.search(r"Added:\s+1\b", text) and re.search(r"Changed:\s+1\b", text), text


def test_diff_of_two_databases(tmp_path):
    """Both have a table of the same name, and only one of them can be `src`."""
    for name, qty in (("a.db", 6), ("b.db", 7)):
        with sqlite3.connect(tmp_path / name) as conn:
            conn.execute("CREATE TABLE items (id INTEGER, qty INTEGER)")
            conn.executemany("INSERT INTO items VALUES (?, ?)", [(1, 5), (2, qty)])
    text = run([str(tmp_path / "a.db"), "diff", str(tmp_path / "b.db"), "--key", "id"]).output
    assert re.search(r"Changed:\s+1\b", text), text


# ── Signed amounts ────────────────────────────────────────────────────────────

_SIGNED = ("date,category,amount\n2026-01-01,salary,3000\n2026-01-02,food,-50\n"
           "2026-01-09,rent,-900\n2026-02-03,food,-70\n2026-02-04,fee,0\n2026-02-05,void,\n")
_TYPED = ("date,category,amount,type\n2026-01-01,salary,3000,income\n2026-01-02,food,50,expense\n"
          "2026-01-09,rent,900,expense\n2026-02-03,food,70,expense\n"
          "2026-02-04,fee,0,\n2026-02-05,void,,\n")


@pytest.mark.parametrize("argv", [
    ["money-summary"], ["expenses-by", "category"], ["income-expense"], ["largest"],
    ["burn-rate", "--budget", "500"], ["money-report"], ["drill", "food"],
    ["spend-by-weekday"], ["note-analysis", "--note", "category"], ["forecast"],
    ["fixed-variable"], ["subscriptions", "--note", "category"],
], ids=lambda a: a[0])
def test_signed_amounts_read_like_a_typed_file(tmp_path, argv):
    """A bank export without a type column must give the same answer as one with it."""
    signed, typed = tmp_path / "signed.csv", tmp_path / "typed.csv"
    signed.write_text(_SIGNED)
    typed.write_text(_TYPED)
    got = runner.invoke(app, [str(signed), *argv], catch_exceptions=False)
    assert "negative amounts as expenses" in ANSI_RE.sub("", got.stderr).replace("\n", " ")
    want = runner.invoke(app, [str(typed), *argv], catch_exceptions=False)
    assert got.stdout.replace("signed", "typed").split() == want.stdout.split()


def test_unsigned_file_without_a_type_column_is_all_spending():
    result = runner.invoke(app, [EXPENSES, "money-summary"], catch_exceptions=False)
    assert "negative amounts" not in result.stderr
    assert re.search(r"expenses\s+6,700\.50", ANSI_RE.sub("", result.stdout))


# ── Layout and labels ─────────────────────────────────────────────────────────

def test_weekmap_values_sit_under_their_weekday(tmp_path):
    src = tmp_path / "d.csv"
    src.write_text("date,v\n2026-06-07,5\n")      # a Sunday
    lines = run([str(src), "weekmap", "--date", "date", "--value", "v"]).output.splitlines()
    header = next(line for line in lines if "Mon" in line)
    row = next(line for line in lines if "W23" in line)
    assert row.rstrip()[-1] != "."
    assert header.index("Sun") <= len(row.rstrip()) - 1 < header.index("Sun") + 3


def test_time_summary_months_are_chronological(tmp_path):
    out = run([EXPENSES, "time-summary", "--date", "date"]).output
    assert out.index("Jan ") < out.index("Feb ") < out.index("Apr ")
    src = tmp_path / "d.csv"
    src.write_text("date\n2026-01-05\n2025-12-05\n")
    out = run([str(src), "time-summary", "--date", "date"]).output
    assert out.index("Dec 2025") < out.index("Jan 2026")


def test_note_analysis_total_covers_merchants_not_shown():
    for argv in (["note-analysis"], ["note-analysis", "--limit", "2"]):
        assert "Grand total: 2,281.97" in run([MONEY, *argv]).output


def test_money_report_period_is_the_month_asked_for():
    out = run([MONEY, "money-report", "--month", "2026-06"]).output
    assert "2026-06-01 → 2026-06-30" in out


def test_box_and_rolling_labels_are_whole():
    out = run([EXPENSES, "box", "amount"]).output
    assert "2550" not in out
    assert "trend" in run([EXPENSES, "rolling", "--date", "date", "--value", "amount"]).output


@pytest.mark.parametrize("flag", ["--ascii", "--unicode"])
def test_bar_values_line_up(tmp_path, flag):
    src = tmp_path / "d.csv"
    src.write_text("k,v\na,1000.5\nb,7.25\nc,-5\n")
    out = run([flag, str(src), "bar", "k", "--sum", "v"]).output
    rows = [line for line in out.splitlines() if line.startswith(("  a ", "  b ", "  c "))]
    assert len({len(r) for r in rows}) == 1 and rows[2].endswith("-5.00"), out


@pytest.mark.parametrize("name,path,args", CASES, ids=[c[0] for c in CASES])
def test_full_colour_fits_the_terminal(name, path, args, tmp_path, monkeypatch):
    """Piped output has no colour, so the coloured drawing needs a run of its own."""
    monkeypatch.setattr(console, "_color_system", ColorSystem.TRUECOLOR)
    monkeypatch.setattr(console, "_width", 80)
    args = [str(tmp_path / "out") if name.startswith("export") else a for a in args]
    out = runner.invoke(app, [path, *args], color=True, catch_exceptions=False).output
    plain = re.sub(r"\x1b\[[\d;]*m", "", out)
    assert name.startswith("export") or "\x1b[" in out
    assert max(map(cell_len, plain.splitlines())) <= 80


# ── Blank amounts ─────────────────────────────────────────────────────────────

_BLANK = "at,category,amount\n2026-01-01 09:00:00,food,10\n2026-02-01 10:00:00,misc,\n"
_BLANK_TYPED = ("date,category,subcategory,amount,type\n2026-01-01,food,lunch,10,expense\n"
                "2026-01-02,food,tea,,expense\n2026-01-03,misc,,,expense\n")


@pytest.mark.parametrize("text,argv", [
    (_BLANK, ["bar", "category", "--sum", "amount"]),
    (_BLANK, ["bar", "category", "--avg", "amount"]),
    (_BLANK, ["group-by", "category", "--sum", "amount", "--bar"]),
    (_BLANK, ["composition", "category", "--sum", "amount"]),
    (_BLANK, ["rolling", "--date", "at", "--value", "amount"]),
    (_BLANK, ["cumulative", "--date", "at", "--value", "amount"]),
    (_BLANK, ["by-hour", "--date", "at", "--sum", "amount"]),
    (_BLANK_TYPED, ["expenses-by", "category"]),
    (_BLANK_TYPED, ["money-report"]),
    (_BLANK_TYPED, ["drill", "food"]),
], ids=lambda v: " ".join(v) if isinstance(v, list) else "")
def test_a_group_with_only_blank_amounts_sums_to_nothing(tmp_path, text, argv):
    """sum() over no values is NULL, which is no number to draw or to add up."""
    src = tmp_path / "blank.csv"
    src.write_text(text)
    assert run([str(src), *argv]).output.strip()


# ── Periods ───────────────────────────────────────────────────────────────────

def test_the_week_holding_new_year_is_one_week(tmp_path):
    """Monday 29 December 2025 to Sunday 4 January 2026."""
    src = tmp_path / "wk.csv"
    src.write_text("date,amount\n2025-12-29,10\n2025-12-31,10\n2026-01-01,10\n2026-01-04,10\n"
                   "2026-01-05,10\n")
    text = run([str(src), "time", "--date", "date", "--by", "week", "--sum", "amount"]).output
    assert re.findall(r"\d{4}-W\d\d", text) == ["2026-W01", "2026-W02"]


def test_compare_periods_refuses_a_period_it_does_not_know():
    result = runner.invoke(app, [EXPENSES, "compare-periods", "--date", "date",
                                 "--value", "amount", "--period", "quarter"])
    assert isinstance(result.exception, DvError)
    assert "quarter" in result.exception.message


# ── Mistakes in .dv.yml ───────────────────────────────────────────────────────

@pytest.mark.parametrize("settings,argv,says", [
    ("default_limit: many\n",        ["head"],          "default_limit"),
    ("charts: 5\n",                  ["head"],          "charts"),
    ("charts:\n  width: wide\n",     ["head"],          "width"),
    ("aliases:\n  - a\n",            ["alias", "a"],    "aliases"),
    ("aliases:\n  a:\n    group_by: category\n    limit: few\n", ["alias", "a"], "limit"),
], ids=["limit", "charts", "width", "aliases", "alias limit"])
def test_a_mistake_in_the_settings_is_explained(tmp_path, settings, argv, says):
    """It is the user's file, so what is wrong with it is theirs to be told."""
    (tmp_path / ".dv.yml").write_text(settings)
    src = tmp_path / "expenses.csv"
    src.write_text(Path(EXPENSES).read_text())
    result = runner.invoke(app, [str(src), *argv])
    assert isinstance(result.exception, DvError), repr(result.exception)
    assert says in result.exception.message


# ── Awkward column names ──────────────────────────────────────────────────────

@pytest.mark.parametrize("argv", [
    ["bar", 'size "L"', "--sum", "amount"], ["composition", 'size "L"'],
    ["top", 'size "L"', "--by", "amount"], ["report"],
    ["timeline", "--start", 'the "day"', "--end", 'the "day"', "--label", 'size "L"'],
    ["time-summary", "--date", 'the "day"'], ["streak", "--date", 'the "day"'],
    ["by-hour", "--date", 'the "day"', "--sum", "amount"],
    ["rolling", "--date", 'the "day"', "--value", "amount"],
    ["weekmap", "--date", 'the "day"', "--value", "amount"],
    ["before-after", "--date", 'the "day"', "--value", "amount", "--cutoff", "2026-01-02"],
    ["countdown", "--date", 'the "day"', "--label", 'size "L"'],
], ids=lambda a: a[0])
def test_a_quote_in_a_column_name_is_just_part_of_the_name(tmp_path, argv):
    src = tmp_path / "quoted.csv"
    src.write_text('"size ""L""","the ""day""",amount\na,2026-01-01,1\nb,2026-01-02,2\n'
                   'a,2026-01-03,3\n')
    assert run([str(src), *argv]).output.strip()


def test_negative_totals_still_get_bars(tmp_path):
    """A bank export writes spending below zero, and a chart of it was all labels."""
    src = tmp_path / "neg.csv"
    src.write_text("category,amount\nfood,-40\nrent,-900\nrefund,90\n")
    text = run(["--ascii", str(src), "bar", "category", "--sum", "amount"]).output
    bars = {line.split()[0]: line.count("#") for line in text.splitlines() if "  " in line.strip()}
    assert bars["rent"] > bars["refund"] > bars["food"] > 0, text


def test_a_list_of_numbers_is_not_a_numeric_column(tmp_path):
    """Its type, BIGINT[], has INT in it, and float() of a list is a traceback."""
    src = tmp_path / "l.ndjson"
    src.write_text('{"tags":[1,2],"n":1}\n{"tags":[3],"n":2}\n')
    result = runner.invoke(app, [str(src), "hist", "tags"])
    assert isinstance(result.exception, DvError), repr(result.exception)
    assert "not numeric" in result.exception.message
    assert run([str(src), "hist", "n"]).output.strip()


@pytest.mark.parametrize("path,argv", [
    (EXPENSES, ["box", "amount"]),
    (TASKS,    ["timeline", "--start", "start", "--end", "end", "--label", "task"]),
    (TASKS,    ["gantt", "--start", "start", "--end", "end", "--label", "task"]),
    (SESSIONS, ["sessions"]),
], ids=lambda v: v[0] if isinstance(v, list) else "")
def test_every_chart_follows_the_configured_width(tmp_path, path, argv):
    """`charts: width:` is the --width nobody typed."""
    src = tmp_path / Path(path).name
    src.write_text(Path(path).read_text())
    usual = run([str(src), *argv]).output
    (tmp_path / ".dv.yml").write_text("charts:\n  width: 24\n")
    assert run([str(src), *argv]).output == run([str(src), *argv, "--width", "24"]).output != usual


# ── Option values ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("path,argv,says", [
    (MONEY,    ["money-report", "--month", "2026-6"],  "--month"),
    (EXPENSES, ["bar", "category", "--limit", "-1"],   "limit"),
    (EXPENSES, ["table", "--limit", "-1"],             "limit"),
], ids=lambda v: v[0] if isinstance(v, list) else "")
def test_a_value_that_cannot_be_meant_is_refused(path, argv, says):
    """Rather than an empty report, or an error from three layers down."""
    result = runner.invoke(app, [path, *argv])
    assert isinstance(result.exception, DvError), repr(result.exception)
    assert says in result.exception.message


@pytest.mark.parametrize("path,argv", [
    (EXPENSES, ["rolling", "--date", "date", "--value", "amount", "--window", "0"]),
    (EXPENSES, ["head", "-n", "-1"]),
    (MONEY,    ["drill", "food", "--limit", "-1"]),
    (MONEY,    ["forecast", "--history", "0"]),
], ids=lambda v: v[0] if isinstance(v, list) else "")
def test_a_number_out_of_range_is_a_usage_error(path, argv):
    result = runner.invoke(app, [path, *argv])
    assert result.exit_code == 2, repr(result.exception)
    assert "Invalid value" in result.output


def test_forecast_carries_on_from_the_last_month_in_the_file():
    """Not from today's: examples/money.csv ends in June 2026 whenever this is run."""
    result = runner.invoke(app, [MONEY, "forecast", "--forward", "8"])
    months = re.findall(r"^\s*(\d{4}-\d\d)\s", _Result(result).output, re.M)
    assert months == ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12",
                      "2027-01", "2027-02"], months


def test_report_scans_for_the_schema_once(monkeypatch):
    """It is the widest query there is: three aggregates for every column."""
    import dv.core.stats
    calls = []
    real = dv.core.stats.get_schema
    monkeypatch.setattr(dv.core.stats, "get_schema", lambda ds: calls.append(ds) or real(ds))
    run([EXPENSES, "report"])
    assert not calls


# ── Columns named like the answer ─────────────────────────────────────────────

@pytest.mark.parametrize("argv,shows", [
    (["top", "total", "--by", "amount"],          r"1\s+rent\s+35\.00\s+53\.8%"),
    (["bar", "count"],                            r"^\s*a\s+#+\s+2\s*$"),
    (["bar", "total", "--sum", "amount"],         r"rent\s+#+\s+35\b"),
    (["composition", "total", "--sum", "amount"], r"rent\s+53\.8%"),
    (["group-by", "count", "--bar"],              r"^\s*a\s+#+\s+2\s*$"),
    (["expenses-by", "total"],                    r"rent\s+#+\s+35\.00\s+53\.8%"),
    (["money-report", "--category-col", "total"], r"rent\s+#+\s+35\.00"),
    (["drill", "food", "--category-col", "total", "--subcat", "count"], r"a\s+#+\s+30\.00"),
], ids=lambda v: v[0] if isinstance(v, list) else "")
def test_a_column_named_like_the_total_is_still_the_column(tmp_path, argv, shows):
    """Read back by name, the group and its sum were one value: numbers for labels, or a crash."""
    src = tmp_path / "named.csv"
    src.write_text("total,count,amount,type,date\nfood,a,10,expense,2026-01-01\n"
                   "food,a,20,expense,2026-01-02\nrent,b,35,expense,2026-01-03\n")
    text = run(["--ascii", str(src), *argv]).output
    assert re.search(shows, text, re.M), text

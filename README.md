# dv - Personal Terminal DataView

[![CI](https://github.com/DavidTbilisi/dataview/actions/workflows/ci.yml/badge.svg)](https://github.com/DavidTbilisi/dataview/actions/workflows/ci.yml)

Local-first CLI for inspecting, querying, and visualizing structured data in a terminal.
Powered by DuckDB, rendered with Rich.

```
any file -> summary / query / chart / report
```

No web server. No frontend. Just files and terminal output.

## Install

Requires Python 3.11+ and [uv](https://github.com/astral-sh/uv).

```bash
git clone <repo>
cd dataview
uv sync
```

Run with:

```bash
uv run dv --help
```

To have `dv` in every directory, install it as a tool. It keeps reading the code
here, so changes take effect without installing again:

```bash
uv tool install --editable .
dv --help
```

## CLI shape

```bash
dv <file> <command> [options]
```

Input files are registered in DuckDB as table `data`, so SQL commands can target that name directly.

Global flags:

```bash
--ascii            plain ASCII instead of Unicode blocks and lines
--unicode          the default; overrides `unicode: false` in .dv.yml
--json             emit the command's data as JSON instead of drawing it
--where, -w <sql>  filter the rows every command sees
--table <name>     pick a table inside a multi-table SQLite/DuckDB file
--format, -f <fmt> read the input as this format instead of guessing
--decimal <mark>   the decimal mark in a CSV's numbers: `--decimal ,` for 1,5
--theme <name>     colours for this run; `dv themes` lists them
--version          show the version and exit
```

Global flags go before the input file: `dv --ascii expenses.csv bar category`.
Putting one after it is an error that tells you so.

### Reading from a pipe

`-` in place of the filename reads stdin, so `dv` sits in the middle of a
pipeline as easily as at the end of one:

```bash
curl -s https://example.com/export.csv | dv - summary
zcat logs.csv.gz | dv - bar level
psql -c "copy (select ...) to stdout csv header" | dv - hist duration
```

The format is guessed from the content - CSV, TSV, JSON, NDJSON, Parquet and
gzip of any of them all arrive without an extension to read. When the guess is
wrong, or a file on disk has a misleading name, say so:

```bash
dv --format csv access_log summary
```

The `-` is optional when the first word is a command, so this works too:

```bash
cat expenses.csv | dv bar category
```

dv reads its input several times - schema, then the query, then the aggregates
- so a pipe is spooled to a temporary file first. It is streamed there in
chunks and deleted on exit, so piping something larger than memory is fine.

### Many files at once

A pattern in place of the filename reads every file it matches as one table:

```bash
dv 'logs/2026-*.csv' summary
dv 'exports/**/*.parquet' group-by category --sum amount
dv logs/*.csv bar level          # unquoted works too; the shell expands it
```

Files are read in sorted order, so `2026-01` comes before `2026-02`. Every row
carries a `filename` column naming the file it came from, which is usually the
first thing you want to know:

```bash
dv 'logs/*.csv' group-by filename --count
dv 'logs/*.csv' table --where "filename = 'jan.csv'"
```

Columns are matched by name, so a file with an extra column contributes it and
the others read `NULL` there - nothing is dropped for not being in the first
file. `summary` reports how many files it read, so you can check the pattern
caught what you meant. Every file has to be the same format; mixing them is an
error that says which are which.

(If your data already has a `filename` column, the tag is called `_filename`
instead so yours is left alone.)

### JSON output

`--json` makes every command that renders data emit that data instead of
drawing it, so `dv` composes with `jq` and friends:

```bash
dv --json examples/expenses.csv group-by category --sum amount | jq '.[0].total'
dv --json examples/books.csv schema | jq -r '.columns[] | select(.missing > 0) | .name'
dv --json examples/money.csv money-summary | jq -r '"saved \(.saved) at \(.savings_rate|round)%"'
dv --json examples/expenses.csv bar category | jq -r '.[] | [.label, .value] | @csv'
```

What you get is the data behind the picture, never the picture: `bar` gives
labels and values, `hist` gives bin edges and counts, `box` gives the five
numbers, `streak` gives the streak rather than the rows it was computed from.

stdout carries the JSON document and nothing else - warnings, errors and the
row-cap notice all go to stderr, so a pipeline stays clean. Commands that
produce several sections (`report`) return an object keyed by section name;
everything else returns its rows or its object directly. The two exporters
write a file rather than a stream, so they have no JSON form.

### Filtering

`--where` takes a SQL condition and applies it as `data` is loaded, so every
command - charts, reports and raw `query` included - sees only the matching
rows. It saves dropping to SQL and losing the renderer:

```bash
dv --where "amount > 100" examples/expenses.csv summary
dv --where "category = 'food'" examples/expenses.csv bar method
dv -w "date >= '2026-06-01'" examples/money.csv money-report
```

It composes with `table --where`, which narrows further, and exported reports
record the filter they were built with.

Charts use Unicode blocks and 24-bit colour, stepped down on terminals with
fewer colours. Colour is left out when output is piped or `NO_COLOR` is set, and
charts that rely on it switch to symbols. `--ascii` is for terminals or screen
readers that cannot handle the block characters.

Set `DV_TRACEBACK=1` to see the full Python traceback instead of a one-line
error message.

## The interactive screen

```bash
dv examples/expenses.csv tui
```

A table to move around in, plus the summary, the schema, charts and queries, on
one screen. `?` lists the keys; the main ones:

- arrows move, `s` sorts, `/` finds, `enter` shows a whole row, `=` keeps only rows
  with this value
- `c` charts the column under the cursor; on the Chart tab the arrows change the
  chart and its columns, and the matching `dv` command is shown above it
- `f` filters every tab with a SQL condition, `x` clears it
- `:` runs SQL or any `dv` command
- the mouse selects, sorts and scrolls; `q` quits

Nothing you do to the rows here changes the file. `r` reads it again.

## Quick start

```bash
dv examples/expenses.csv schema
dv examples/expenses.csv summary
dv examples/expenses.csv query "SELECT category, sum(amount) AS total FROM data GROUP BY category ORDER BY total DESC"
dv examples/expenses.csv bar category
dv examples/tasks.csv gantt --start start --end end --label task --status status
dv examples/money.csv money-report
```

## Commands

### Inspect and query

- `schema` — column types, missing counts, unique counts
- `head` — first N rows as a table
- `summary` — row count, column types, missing, duplicates, numeric stats
- `describe` — numeric column statistics only (count, min, max, mean, median, std)
- `missing` — missing value counts per column
- `table` — filtered, sorted, paginated table view
- `query` — run raw SQL (table name is `data`)
- `report` — full auto-report: schema + summary + charts

```bash
dv examples/expenses.csv schema
dv examples/expenses.csv head -n 5
dv examples/expenses.csv table --where "amount > 30" --sort amount --desc
dv examples/expenses.csv query "SELECT * FROM data LIMIT 20"
```

`query` renders at most 200 rows by default and reports how many matched
(`showing 200 of 3,000,000 rows`). Raise it with `--limit`, or pass `--all` to
render everything.


### Aggregation

- `group-by` — group by a column with count/sum/avg aggregations
- `pivot` — cross-tab two columns
- `top` — top N values by a numeric column

```bash
dv examples/expenses.csv group-by category --sum amount
dv examples/expenses.csv group-by category --count --bar
dv examples/expenses.csv pivot category date --sum amount
dv examples/expenses.csv top category --by amount
```

### Charts and visuals

- `bar` — horizontal bar chart for a categorical column
- `hist` — histogram of a numeric column
- `spark` — sparkline of a numeric column over time (`--width` glyphs)
- `scatter` — scatter plot of two numeric columns; brighter where points crowd
- `composition` — stacked composition chart (category × period)
- `box` — box plot (min/Q1/median/Q3/max)
- `outliers` — flag statistical outliers in a numeric column
- `heatmap` — density grid (two categorical columns)
- `city` — two columns as a wireframe city, each building as tall as its amount; dates become
  months. Front buildings can hide others: `pivot` prints the same numbers
- `timeline` — compact event timeline
- `gantt` — Gantt chart with status, progress, milestones
- `tree` — hierarchical tree from a path column
- `graph` — flowchart of nodes and links, from one row per link (`--node X` to focus,
  `--3d` for a lit, turning view: drag to turn, wheel to zoom, click a node to pick it out,
  `tab` for the next one, `q` to quit; pulses run towards each link's target)
- `sequence` — messages between participants, in order, from one row per message
- `kanban` — a board with one column per status and one card per row
- `sankey` — amounts flowing between nodes, from one row per flow (`--from`/`--to`), or how
  rows split across columns you name in turn
- `treemap` — parts of a whole as tiles, by one column or a column within another
- `radar` — compare a few items across 3 to 12 numeric columns; each axis ends at its own
  largest value unless `--max` sets one end for all
- `quadrant` — items in four zones by two numbers, split at the medians (`--split-x`,
  `--split-y`) and named with `--zones`
- `journey` — steps in order and how each one went, as a path along a scale
- `gitgraph` — commits with lines to their parents, from one row per commit
- `er` — tables and foreign keys of a SQLite or DuckDB file; each arrow points at the table
  the key refers to (`--table X` before the file to draw only what surrounds X)
- `calendar` — monthly calendar heatmap

```bash
dv examples/expenses.csv bar category
dv examples/expenses.csv hist amount --bins 12
dv examples/expenses.csv city category date --sum amount
dv examples/expenses.csv spark amount --by date
dv examples/tasks.csv gantt --start start --end end --label task --status status --progress progress
dv examples/books.csv tree --path category/status/title
dv examples/links.csv graph --from source --to target
dv examples/links.csv graph --3d
dv examples/messages.csv sequence --label message
dv examples/tasks.csv kanban status --label task
dv examples/flows.csv sankey --sum amount
dv examples/money.csv sankey account category --sum amount
dv examples/books.csv treemap category title --sum pages
dv examples/scores.csv radar student math physics history art music
dv examples/ideas.csv quadrant effort value --label idea --zones "Do now,Plan,Maybe,Avoid"
dv examples/journey.csv journey --section section --who who
dv examples/commits.csv gitgraph --label message --refs refs
dv examples/shop.db er
```

To draw a real repository, pipe its log in:

```bash
(printf 'commit\tparents\trefs\tmessage\n'; git log --all --format='%h%x09%p%x09%D%x09%s') |
  dv --format tsv - gitgraph --label message --refs refs
```

### Time analysis

- `time-summary` — date range, gaps, most active period
- `time` — aggregate by hour/day/week/month/year with optional sum/count/avg
- `by-hour` — count distribution by hour of day
- `streak` — longest consecutive active days
- `gaps` — gaps between events
- `compare-periods` — side-by-side period comparison table
- `weekmap` — week × weekday heatmap grid
- `rolling` — values with rolling average and trend arrows
- `cumulative` — running total with inline progress bars
- `duration` — distribution of durations between two date columns
- `before-after` — compare stats before vs after a cutoff date
- `countdown` — days until, or since, each deadline
- `sessions` — when in the day each session ran, one 24-hour line per day

```bash
dv examples/expenses.csv time-summary --date date
dv examples/expenses.csv time --date date --by month --sum amount
dv examples/expenses.csv by-hour --date date
dv examples/expenses.csv weekmap --date date --value amount
dv examples/expenses.csv rolling --date date --value amount --window 7
dv examples/expenses.csv cumulative --date date --value amount
dv examples/tasks.csv duration --start start --end end
dv examples/expenses.csv before-after --date date --value amount --cutoff 2026-04-01
dv examples/expenses.csv compare-periods --date date --value amount --period month
dv examples/tasks.csv countdown --date end --label task
dv examples/sessions.csv sessions
```

### Money analysis

Designed for files with `date`, `type` (income/expense), `category`, and `amount` columns.
Without a `type` column, negative amounts are read as expenses and positive ones as income;
a file with no negative amounts is treated as all spending.
All commands degrade gracefully when the `type` column is absent.

- `money-summary` — income, expenses, saved, savings rate, cashflow status
- `expenses-by` — bar chart of expenses by any column (default: category)
- `income-expense` — income vs expense per period, with savings rate and trend
- `largest` — top N transactions by amount
- `budget` — actual vs budgeted per category (reads a `--budget <file>.yml`)
- `burn-rate` — daily pace vs budget, projected spend, and safe daily allowance
- `subscriptions` — auto-detect recurring payments (appear in 2+ months)
- `money-report` — full report: summary + category bars + budget + largest + cashflow
- `drill` — one category: its subcategories and its largest transactions
- `spend-by-weekday` — average or total spending by day of the week
- `note-analysis` — count, total and average per merchant or note
- `forecast` — the months after the file ends, from the average of its last ones
- `fixed-variable` — which categories cost the same every month and which do not

```bash
dv examples/money.csv money-summary
dv examples/money.csv expenses-by category
dv examples/money.csv income-expense
dv examples/money.csv largest --limit 10
dv examples/money.csv budget category --budget examples/budget.yml
dv examples/money.csv burn-rate --month 2026-06 --budget 1500
dv examples/money.csv subscriptions --min-months 2
dv examples/money.csv money-report --month 2026-06
dv examples/money.csv drill food
dv examples/money.csv spend-by-weekday
dv examples/money.csv note-analysis
dv examples/money.csv forecast --history 3 --forward 3
dv examples/money.csv fixed-variable
```

### Compare and export

- `diff` — compare two files by a key column
- `export-md` — export summary + charts to a Markdown file
- `export-html` — the same report as a self-contained HTML page
- `alias` — run a saved view from `.dv.yml`

```bash
dv examples/expenses.csv diff examples/money.csv --key date
dv examples/expenses.csv export-md report.md
dv examples/expenses.csv export-html report.html
dv examples/expenses.csv alias money
```

## Screenshots

![summary](docs/screenshots/summary.svg)
![schema](docs/screenshots/schema.svg)
![bar](docs/screenshots/bar.svg)
![hist](docs/screenshots/hist.svg)
![heatmap](docs/screenshots/heatmap.svg)
![city](docs/screenshots/city.svg)
![gantt](docs/screenshots/gantt.svg)
![weekmap](docs/screenshots/weekmap.svg)
![money-report](docs/screenshots/money_report.svg)
![income-expense](docs/screenshots/income_expense.svg)
![sessions](docs/screenshots/sessions.svg)

Every other command is in the [gallery](docs/gallery.md).

## Working on large files

Charts aggregate in DuckDB rather than in Python, so what comes back is bounded
by the size of the chart, not the size of the file. On a 3 million row CSV:

| Command | Before | After |
|---------|--------|-------|
| `query "select * from data"` | did not finish | 0.6s |
| `spark amount` | 36s, 4.1 GB | 0.5s, 296 MB |
| `hist amount` | 3.2s, 1.2 GB | 0.6s, 271 MB |
| `head -n 3` | 0.59s, 265 MB | 0.36s, 107 MB |

Commands that only need a peek at the start of the file - `head`, `table` and a
capped `query` - register the input as a view, so DuckDB pushes their `LIMIT`
into the scan instead of parsing every row first. Commands that query the source
repeatedly still parse it once into memory.

Small inputs are unaffected: `scatter` still plots every point exactly below
20,000 rows, and chart output is byte-for-byte what it was.

Converting a file you query often to Parquet is the biggest single win - DuckDB
aggregates over it about 30x faster than over the equivalent CSV:

```bash
dv data.csv query "COPY data TO 'data.parquet' (FORMAT PARQUET)" --all
dv data.parquet summary
```

## Supported formats

| Extension | Format |
|-----------|--------|
| `.csv` | CSV |
| `.tsv` | TSV |
| `.json` | JSON |
| `.jsonl` / `.ndjson` | Newline-delimited JSON |
| `.parquet` | Parquet |
| `.sqlite` / `.db` | SQLite |
| `.duckdb` | DuckDB |

Text formats also read gzipped: `.csv.gz`, `.tsv.gz`, `.json.gz`, `.jsonl.gz`.

A CSV that writes numbers as `1,5` reads them as text, so say what the comma is:

```bash
dv --decimal , export.csv describe
```

or set `decimal: ","` in `.dv.yml` for every file beside it. Grouped numbers such
as `1.234,56` then read as numbers too, in a column where every value is grouped
in threes - so `10.0.0.1` stays text. `--decimal .` does the same for `1,234.56`.
Checking that takes the whole column, so with `--decimal` even `head` reads the
whole file first.

A SQLite or DuckDB file with one table loads it as `data`. With several, pass
`--table <name>` to choose; the others stay queryable under their own names, so
`query` can join across them:

```bash
dv --table orders shop.db schema
dv --table orders shop.db query "SELECT c.name FROM data o JOIN customers c ON o.customer_id = c.id"
```

## Themes

```bash
dv themes           # list them, with a sample of each
dv themes neon      # use this one from now on
```

`amber` (the default), `neon`, `green` and `blue` are for dark terminals, `light`
for ones with a light background. In the tui, `t` steps through them. HTML
reports use the theme too, except when printed.

The first of these that is set decides:

1. `dv --theme neon <file> <command>`, for one run
2. `theme: neon` in `.dv.yml`, for one project
3. the one picked with `dv themes`, kept in `~/.config/dv/theme`

Your own go in `~/.config/dv/themes.yml`. Name a base and only what differs from
it, with the quotes, as YAML reads a bare `#` as a comment:

```yaml
ocean:
  base: blue
  paper: "#d8f0ff"                  # text
  line: "#1c7c9c"                   # frames and rules
  named: {cyan: "#40e0d0"}          # titles and what is selected
  series: ["#40e0d0", "#ff8c69", "#ffe08a", "#7aa2ff"]     # one per group
```

The other settings are `night` (background), `lit` (its alternate rows), `ink`
(text on fills), `glow`, `grey`, `bar`, `found`, `sky`, `heat` and `cool`; `named`
also takes `magenta`, `green`, `yellow`, `blue` and `red`.

## Config

Optional `.dv.yml`, looked up next to the input file, then in the working
directory, then at `~/.dv.yml`. The first file found wins.

```yaml
default_limit: 50        # rows when a command has no --limit of its own
unicode: true            # overridden by --unicode / --ascii
date_format: "%Y-%m-%d"  # how dates are displayed
theme: neon              # colours for this project; see Themes
decimal: ","             # for CSVs that write 1,5; overridden by --decimal
charts:
  width: 60              # default chart width
aliases:                 # saved views, run with: dv <file> alias <name>
  money:
    group_by: category
    sum: amount
  methods:
    group_by: method
    sum: amount
    limit: 10
```

```bash
dv examples/expenses.csv alias money
```

`budget` is separate: it takes an explicit `--budget <file>.yml` of
`category: amount` entries (see `examples/budget.yml`).

## Development

Run the tests and the linter - CI runs exactly these, on Python 3.11 through
3.14:

```bash
uv run pytest
uv run ruff check .
uv run ruff check . --fix    # for the mechanical ones
```

`ruff format` is deliberately not used: this codebase aligns assignments and
option blocks into columns on purpose, and the formatter would collapse them.

Project layout:

```text
dv/
  main.py           CLI commands (Typer)
  core/             Detection, query, schema, stats, config
  render/           Terminal tables and chart renderers
  tui/              The interactive screen
examples/           Sample datasets
tests/              Unit tests
```

## Stack

- [Typer](https://typer.tiangolo.com/) - CLI framework
- [Rich](https://github.com/Textualize/rich) - terminal rendering
- [DuckDB](https://duckdb.org/) - analytics query engine
- [uv](https://github.com/astral-sh/uv) - environment and package management
- [ruff](https://docs.astral.sh/ruff/) - linting

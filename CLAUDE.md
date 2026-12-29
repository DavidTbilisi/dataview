# dv

A local command-line tool that reads a file into DuckDB as a table named `data`
and prints a summary, a query result or a chart: `dv <file> <command> [options]`.
The README is the user's guide; this file is how the code is put together.

## What it must stay

- Local files in, terminal text out. No web server, frontend, auth or database server.
- DuckDB does the analytics. The dependencies are typer, rich, duckdb and pyyaml;
  do not add one for something a few lines can do (there is no pandas).
- Queries live in `dv/core`, drawing in `dv/render`. A command joins the two.
- Charts draw in Unicode by default and in plain ASCII with `--ascii`. A new one needs both.

## Layout

```text
dv/app.py        the Typer app, the global options, and ds() - the input as a DataSource
dv/main.py       entry point (dv.main:cli): argv fixes, error lines, help headings
dv/commands/     one module per group of commands; each registers on the shared app
dv/core/         format detection, loading into DuckDB, schema, stats, config, SQL helpers
dv/render/       one renderer per view, plus theme.py, common.py and json_out.py
dv/tui/          the interactive screen, drawn by hand on render/screen.py (no Textual)
tests/           test_cli.py runs every command on the files in examples/
                 test_messy.py runs them again on untidy copies: blank cells, one row, none
scripts/gen_screenshots.py    writes docs/screenshots/ and docs/gallery.md
```

## Check your work

```bash
uv run pytest            # runs in parallel; add -n 0 to run in one process
uv run ruff check .
```

Do not run `ruff format`: assignments and option blocks are aligned in columns on purpose.

## Adding a command

1. Write it in the `dv/commands/` module it belongs to, with `@app.command()`.
   A new module also needs importing in `dv/main.py`, a heading in `_PANELS` there, and
   one in `HEADINGS` in `scripts/gen_screenshots.py`.
2. Get the input with `ds()`, or `ds(stream=True)` if it reads only the first rows.
3. Add a row to `CASES` in `tests/test_cli.py`. A test fails until every command has one.
4. Run `uv run python scripts/gen_screenshots.py`. A test fails until it has a screenshot.
5. Add it to the command list in `README.md`. A test fails until it is there.

## Conventions

- A mistake by the user raises `DvError(message, hint=...)`, which prints as one line.
  A bug stays an ordinary exception. `DV_TRACEBACK=1` shows the traceback for both.
- Column names go into SQL through `cols()` / `numeric_cols()` (`dv/app.py`), which check
  that they exist and quote them, or `ident()` (`dv/core/sql.py`), which only quotes.
  Values go through `?` parameters or `lit()`.
- Break ties in every `ORDER BY` (`order_by_agg`, `order_by_row`), or two runs disagree.
- Renderers print through `dv.render.theme.console`, pick glyphs from `charset()`, and hand
  the data they draw to `emit()` so that `--json` works.
- A global option is declared on the callback in `dv/app.py` and listed in `_GLOBAL_ONLY`
  and, if it takes a value, `_GLOBAL_VALUE_OPTS` in `dv/main.py`. It goes before the file.

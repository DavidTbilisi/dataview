"""Every command, on files nobody tidied first.

The smoke tests in test_cli.py run each command on a clean example. A real file
has blank cells, a single row, or nothing under its header, and a command meets
those by saying so - a `DvError`, or DuckDB's own complaint - never with a
traceback.
"""

import csv
from pathlib import Path

import duckdb
import pytest
from typer.testing import CliRunner

import dv.main  # noqa: F401  (registers all commands on the shared app)
from dv.app import app
from dv.core.errors import DvError
from tests.test_cli import CASES

runner = CliRunner()


def _number(cell: str) -> bool:
    try:
        float(cell)
    except ValueError:
        return False
    return True


# What becomes of the rows under the header.
VARIANTS = {
    "header only":   lambda rows: [],
    "one row":       lambda rows: rows[:1],
    "blank rows":    lambda rows: [r if i % 2 else [""] * len(r) for i, r in enumerate(rows)],
    "blank numbers": lambda rows: [["" if i % 3 == 0 and _number(c) else c for c in r]
                                   for i, r in enumerate(rows)],
    "zeros":         lambda rows: [["0" if _number(c) else c for c in r] for r in rows],
    "negative":      lambda rows: [["-" + c if _number(c) and c[0] != "-" else c for c in r]
                                   for r in rows],
}


def _messy(example: str, variant: str, folder: Path) -> str:
    with open(example, newline="") as f:
        header, *rows = csv.reader(f)
    out = folder / Path(example).name
    with open(out, "w", newline="") as f:
        csv.writer(f).writerows([header, *VARIANTS[variant](rows)])
    return str(out)


@pytest.mark.parametrize("variant", list(VARIANTS))
@pytest.mark.parametrize("argv", [[f, *rest] for _, f, rest in CASES if f.endswith(".csv")],
                         ids=[name for name, f, _ in CASES if f.endswith(".csv")])
def test_a_messy_file_is_never_a_traceback(tmp_path, variant, argv):
    argv = [_messy(a, variant, tmp_path) if a.startswith("examples/") and a.endswith(".csv") else a
            for a in argv]
    result = runner.invoke(app, argv)
    assert isinstance(result.exception, (type(None), SystemExit, DvError, duckdb.Error)), (
        f"dv {' '.join(argv)}\n{type(result.exception).__name__}: {result.exception}")

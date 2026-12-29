import pytest

from dv.core.detect import make_datasource
from dv.core.query import run_query, run_table_query


@pytest.fixture
def ds(tmp_path):
    f = tmp_path / "data.csv"
    f.write_text("name,value\nalice,10\nbob,20\ncarol,30\n")
    return make_datasource(f)


def test_run_query_columns(ds):
    result = run_query(ds, "SELECT name FROM data")
    assert result.columns == ["name"]


def test_run_query_rows(ds):
    result = run_query(ds, "SELECT * FROM data ORDER BY value")
    assert len(result.rows) == 3
    assert result.rows[0]["name"] == "alice"


def test_run_table_query_limit(ds):
    result = run_table_query(ds, limit=2)
    assert len(result.rows) == 2


def test_run_table_query_where(ds):
    result = run_table_query(ds, where="value > 15")
    assert all(r["value"] > 15 for r in result.rows)


def test_run_table_query_sort(ds):
    result = run_table_query(ds, sort="value", desc=True)
    values = [r["value"] for r in result.rows]
    assert values == sorted(values, reverse=True)


def test_run_table_query_sort_keeps_ties_in_file_order(tmp_path):
    """Nothing else decides which of the tied rows a --limit keeps, so two runs could differ."""
    f = tmp_path / "ties.csv"
    f.write_text("name,value\n" + "".join(f"n{i},{i % 2}\n" for i in range(40)))
    result = run_table_query(make_datasource(f), sort="value", limit=5)
    assert [r["name"] for r in result.rows] == ["n0", "n2", "n4", "n6", "n8"]

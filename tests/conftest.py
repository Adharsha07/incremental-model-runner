import textwrap
from pathlib import Path

import duckdb
import pytest

from imr.project import load_project

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "shop"


@pytest.fixture
def con():
    c = duckdb.connect()
    yield c
    c.close()


@pytest.fixture
def example():
    return load_project(EXAMPLE)


@pytest.fixture
def make_project(tmp_path):
    """Write models (name -> sql) to a temp folder and load them."""

    def _make(models: dict, tests: dict | None = None, schema: str = "analytics"):
        mdir = tmp_path / "models"
        mdir.mkdir(exist_ok=True)
        for name, sql in models.items():
            (mdir / f"{name}.sql").write_text(textwrap.dedent(sql).strip() + "\n")
        if tests:
            tdir = tmp_path / "tests"
            tdir.mkdir(exist_ok=True)
            for name, sql in tests.items():
                (tdir / f"{name}.sql").write_text(sql)
        return load_project(tmp_path, schema=schema)

    return _make


@pytest.fixture
def events(con):
    """A raw.events source table with an updated_at column."""
    con.execute("create schema raw")
    con.execute("create table raw.events (id integer, val varchar, updated_at timestamp)")
    con.execute(
        "insert into raw.events values "
        "(1, 'a', '2026-01-01 10:00'), (2, 'b', '2026-01-01 11:00'), (3, 'c', '2026-01-01 12:00')"
    )
    return con

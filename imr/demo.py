"""End-to-end demo: full load, incremental load, late data, and a correctness check.

Three copies of the same project are built side by side in one DuckDB
database, each in its own schema:

- ``naive``    incremental with no lookback window
- ``lookback`` incremental with a 6 hour lookback (the example's setting)
- ``rebuilt``  rebuilt from scratch on day 2, used as the source of truth
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from pathlib import Path

import duckdb

from . import seeds
from .checks import run_tests
from .project import Project, load_project
from .runner import RunResult, Runner

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "shop"


def with_schema(project: Project, schema: str, lookback: str | None = None) -> Project:
    p = copy.deepcopy(project)
    p.schema = schema
    if lookback is not None:
        p.models["fct_orders"].config["lookback"] = lookback
    return p


def table_diff(con: duckdb.DuckDBPyConnection, a: str, b: str) -> int:
    """Rows in ``a`` not in ``b`` plus rows in ``b`` not in ``a``."""
    return con.execute(
        f"select (select count(*) from (select * from {a} except select * from {b})) + "
        f"(select count(*) from (select * from {b} except select * from {a}))"
    ).fetchone()[0]


@dataclass
class DemoReport:
    day1: list[RunResult]
    day2_naive: list[RunResult]
    day2_lookback: list[RunResult]
    day2_full: list[RunResult]
    naive_diff: int
    lookback_diff: int
    tests_failed: int
    tests_total: int


def run_demo(project_dir: Path = EXAMPLE) -> DemoReport:
    con = duckdb.connect()
    base = load_project(project_dir)
    naive = Runner(con, with_schema(base, "naive", lookback="0 seconds"))
    lookback = Runner(con, with_schema(base, "lookback"))
    full = Runner(con, with_schema(base, "rebuilt"))

    seeds.load(con, "day1")
    day1 = lookback.run()
    naive.run()

    seeds.load(con, "day2")
    day2_naive = naive.run()
    day2_lookback = lookback.run()
    day2_full = full.run(full_refresh=True)

    tests = run_tests(con, lookback.project)
    return DemoReport(
        day1=day1,
        day2_naive=day2_naive,
        day2_lookback=day2_lookback,
        day2_full=day2_full,
        naive_diff=table_diff(con, "naive.fct_orders", "rebuilt.fct_orders"),
        lookback_diff=table_diff(con, "lookback.fct_orders", "rebuilt.fct_orders"),
        tests_failed=sum(not t.passed for t in tests),
        tests_total=len(tests),
    )


def _rows(results: list[RunResult]) -> list[str]:
    out = []
    for r in results:
        processed = "-" if r.rows_processed is None else str(r.rows_processed)
        total = "-" if r.rows_in_table is None else str(r.rows_in_table)
        out.append(f"  {r.model:<17} {r.materialized:<12} {r.mode:<12} processed={processed:<6} rows={total}")
    return out


def format_report(rep: DemoReport) -> str:
    fct = lambda rs: next(r for r in rs if r.model == "fct_orders")  # noqa: E731
    lines = ["Day 1: first run builds everything in full"]
    lines += _rows(rep.day1)
    lines += ["", "Day 2 (+200 new orders, 50 status changes, 5 late rows): incremental with 6 hour lookback"]
    lines += _rows(rep.day2_lookback)
    n, lb, f = fct(rep.day2_naive), fct(rep.day2_lookback), fct(rep.day2_full)
    lines += [
        "",
        "fct_orders on day 2:",
        f"  full refresh       processed {f.rows_processed} rows",
        f"  incremental        processed {lb.rows_processed} rows (6 hour lookback)",
        f"  naive incremental  processed {n.rows_processed} rows (no lookback)",
        "",
        "Correctness check against a full rebuild:",
        f"  incremental with lookback differs by {rep.lookback_diff} rows",
        f"  naive incremental differs by {rep.naive_diff} rows (late-arriving orders were skipped)",
        "",
        f"Tests: {rep.tests_total - rep.tests_failed} of {rep.tests_total} passed",
    ]
    return "\n".join(lines)

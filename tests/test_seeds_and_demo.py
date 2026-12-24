import pytest

from imr import seeds
from imr.demo import format_report, run_demo, table_diff


def test_seed_counts(con):
    assert seeds.load(con, "day1") == seeds.DAY1_ORDERS
    assert seeds.load(con, "day2") == seeds.DAY2_NEW + seeds.DAY2_UPDATES + seeds.LATE_ROWS
    assert con.execute("select count(*) from raw.customers").fetchone()[0] == seeds.N_CUSTOMERS
    assert con.execute("select count(distinct order_id) from raw.orders").fetchone()[0] == 1205


def test_seed_is_deterministic():
    assert seeds.day1_rows() == seeds.day1_rows()
    assert seeds.day2_rows() == seeds.day2_rows()
    assert seeds.day1_rows(1) != seeds.day1_rows(2)


def test_late_rows_are_older_than_day1_watermark():
    _, day1 = seeds.day1_rows()
    high_water = max(o[4] for o in day1)
    late = seeds.day2_rows()[-seeds.LATE_ROWS:]
    assert all(o[4] < high_water for o in late)


def test_bad_batch(con):
    with pytest.raises(ValueError):
        seeds.load(con, "day3")


@pytest.fixture(scope="module")
def report():
    return run_demo()


def test_demo_lookback_matches_full_rebuild(report):
    assert report.lookback_diff == 0


def test_demo_naive_misses_late_rows(report):
    assert report.naive_diff == seeds.LATE_ROWS


def test_demo_incremental_processes_fewer_rows(report):
    fct = {name: next(r for r in rs if r.model == "fct_orders") for name, rs in
           [("naive", report.day2_naive), ("lookback", report.day2_lookback), ("full", report.day2_full)]}
    assert fct["naive"].rows_processed == seeds.DAY2_NEW + seeds.DAY2_UPDATES
    assert fct["naive"].rows_processed < fct["lookback"].rows_processed < fct["full"].rows_processed
    assert fct["lookback"].rows_in_table == fct["full"].rows_in_table == 1205


def test_demo_tests_pass(report):
    assert report.tests_total == 12
    assert report.tests_failed == 0


def test_format_report(report):
    text = format_report(report)
    assert "differs by 0 rows" in text
    assert "late-arriving" in text


def test_table_diff(con):
    con.execute("create table a as select * from range(5) t(x)")
    con.execute("create table b as select * from range(3, 8) t(x)")
    assert table_diff(con, "a", "b") == 6
    assert table_diff(con, "a", "a") == 0

"""Deterministic raw data for the example shop project.

``day1`` loads 200 customers and 1,000 orders. ``day2`` appends what a
real source would send next: 200 new orders, 50 status changes to existing
orders (as new versions of those rows), and 5 *late-arriving* orders whose
``updated_at`` is earlier than day 1's high-water mark. Late rows are the
classic way an incremental model silently loses data.
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta

import duckdb

COUNTRIES = ["US", "IN", "GB", "DE", "CA"]
DAY1 = datetime(2026, 12, 1)
DAY2 = datetime(2026, 12, 2)
N_CUSTOMERS = 200
DAY1_ORDERS = 1000
DAY2_NEW = 200
DAY2_UPDATES = 50
LATE_ROWS = 5


def create_raw(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("create schema if not exists raw")
    con.execute(
        "create table if not exists raw.customers ("
        "customer_id integer, name varchar, country varchar, signup_at timestamp)"
    )
    con.execute(
        "create table if not exists raw.orders ("
        "order_id integer, customer_id integer, status varchar, amount_cents integer, updated_at timestamp)"
    )


def _customers(rng: random.Random) -> list[tuple]:
    return [
        (i, f" Customer {i} ", rng.choice(COUNTRIES), DAY1 - timedelta(days=rng.randint(1, 400)))
        for i in range(1, N_CUSTOMERS + 1)
    ]


def _order(rng: random.Random, order_id: int, ts: datetime, status: str = "PLACED") -> tuple:
    return (order_id, rng.randint(1, N_CUSTOMERS), status, rng.randint(500, 50_000), ts)


def day1_rows(seed: int = 7) -> tuple[list[tuple], list[tuple]]:
    rng = random.Random(seed)
    customers = _customers(rng)
    orders = [
        _order(rng, i, DAY1 + timedelta(seconds=rng.randint(0, 86_399)))
        for i in range(1, DAY1_ORDERS + 1)
    ]
    return customers, orders


def day2_rows(seed: int = 7) -> list[tuple]:
    rng = random.Random(seed + 1)
    new = [
        _order(rng, DAY1_ORDERS + i, DAY2 + timedelta(seconds=rng.randint(0, 86_399)))
        for i in range(1, DAY2_NEW + 1)
    ]
    _, day1_orders = day1_rows(seed)
    updated_ids = rng.sample(range(1, DAY1_ORDERS + 1), DAY2_UPDATES)
    by_id = {o[0]: o for o in day1_orders}
    updates = [
        (oid, by_id[oid][1], rng.choice(["SHIPPED", "Returned"]), by_id[oid][3],
         DAY2 + timedelta(seconds=rng.randint(0, 86_399)))
        for oid in updated_ids
    ]
    # Late rows: created late on day 1, but delivered by the source only now.
    first_late = DAY1_ORDERS + DAY2_NEW + 1
    late = [
        _order(rng, first_late + i, DAY1 + timedelta(hours=22, minutes=10 * i))
        for i in range(LATE_ROWS)
    ]
    return new + updates + late


def load(con: duckdb.DuckDBPyConnection, batch: str, seed: int = 7) -> int:
    """Append one batch to the raw tables. Returns the number of order rows added."""
    create_raw(con)
    if batch == "day1":
        customers, orders = day1_rows(seed)
        con.executemany("insert into raw.customers values (?, ?, ?, ?)", customers)
    elif batch == "day2":
        orders = day2_rows(seed)
    else:
        raise ValueError("batch must be 'day1' or 'day2'")
    con.executemany("insert into raw.orders values (?, ?, ?, ?, ?)", orders)
    return len(orders)

# incremental-model-runner

A small, readable version of what dbt does, built on DuckDB. You write SQL models that `ref()` each other; the runner works out the dependency graph, builds models in the right order, loads big fact tables **incrementally** using a watermark, and runs data tests on the results.

The point is to show the moving parts that dbt hides: how `ref()` becomes a build order, what `is_incremental()` really changes, why incremental loads lose late-arriving rows, and what a `unique` test actually runs.

Runs offline. The only dependency is `duckdb`.

## The problem

Rebuilding every table from scratch on every run is simple and always correct, but it gets slow and expensive as tables grow. Incremental models only process new or changed rows. That speed comes with real risks:

- **Late data:** a row that arrives after its timestamp has already been passed by the watermark is skipped forever.
- **Updates:** a changed row has to replace the old version, not sit next to it.
- **Schema changes:** a new column in the query does not exist in the already-built table.

This project makes each of those visible and testable.

## What it supports

| feature | how you write it |
|---|---|
| model | one `.sql` file in `models/`; the file name is the model name |
| dependencies | `{{ ref('stg_orders') }}`, `{{ source('raw', 'orders') }}` |
| materializations | `-- config: materialized=view` / `table` / `incremental` |
| incremental filter | `{% if is_incremental() %} where updated_at > {{ watermark }} {% endif %}` |
| merge or append | `unique_key=order_id` gives merge (delete + insert); no key gives append |
| lookback window | `lookback=6 hours` re-reads the last 6 hours to catch late rows |
| schema changes | `on_schema_change=fail` (default) or `append_new_columns` |
| generic tests | `-- tests: not_null(id), unique(id), accepted_values(status: a\|b), relationships(customer_id -> dim_customers.customer_id)` |
| singular tests | any `.sql` file in `tests/` that returns the bad rows |
| selection | `--select fct_orders`, `+fct_orders` (with parents), `fct_orders+` (with children) |
| full refresh | `--full-refresh` rebuilds incremental models from scratch |
| run log | every build is recorded in `analytics._imr_runs` with rows processed and the watermark |

An incremental model from the example project:

```sql
-- config: materialized=incremental, unique_key=order_id, watermark=updated_at, lookback=6 hours
-- tests: not_null(order_id), unique(order_id), accepted_values(status: placed|shipped|returned), relationships(customer_id -> dim_customers.customer_id)
select order_id, customer_id, status, amount, updated_at
from {{ ref('stg_orders') }}
{% if is_incremental() %}
where updated_at > {{ watermark }}
{% endif %}
```

`{{ watermark }}` compiles to `(select coalesce(max(updated_at), TIMESTAMP '1900-01-01') - INTERVAL '6 hours' from analytics.fct_orders)`. See it with `python -m imr compile fct_orders --incremental`.

## Run it

```bash
git clone https://github.com/Adharsha07/incremental-model-runner
cd incremental-model-runner
pip install -e ".[dev]"

python -m imr demo                         # the whole story in memory, about a second

python -m imr dag                          # build order
python -m imr seed --batch day1            # load day 1 raw data into warehouse.duckdb
python -m imr run                          # first run: everything built in full
python -m imr test                         # 12 data tests
python -m imr seed --batch day2            # new orders, status changes, late rows
python -m imr run --select +fct_orders     # incremental run of fct_orders and its parents
python -m imr run --full-refresh           # rebuild from scratch

pytest                                     # 91 tests
```

## Demo output

The demo builds the example project three times side by side: incremental with no lookback, incremental with a 6 hour lookback, and a full rebuild used as the source of truth.

```text
Day 1: first run builds everything in full
  stg_customers     view         view         processed=-      rows=-
  dim_customers     table        full         processed=200    rows=200
  stg_orders        view         view         processed=-      rows=-
  fct_orders        incremental  full         processed=1000   rows=1000
  customer_revenue  table        full         processed=198    rows=198

Day 2 (+200 new orders, 50 status changes, 5 late rows): incremental with 6 hour lookback
  stg_customers     view         view         processed=-      rows=-
  dim_customers     table        full         processed=200    rows=200
  stg_orders        view         view         processed=-      rows=-
  fct_orders        incremental  incremental  processed=484    rows=1205
  customer_revenue  table        full         processed=200    rows=200

fct_orders on day 2:
  full refresh       processed 1205 rows
  incremental        processed 484 rows (6 hour lookback)
  naive incremental  processed 250 rows (no lookback)

Correctness check against a full rebuild:
  incremental with lookback differs by 0 rows
  naive incremental differs by 5 rows (late-arriving orders were skipped)

Tests: 12 of 12 passed
```

What it shows:

- The incremental run processed **484 rows instead of 1,205**, and the result matches the full rebuild exactly.
- Without a lookback window, the run processed only 250 rows and **silently lost the 5 late-arriving orders**. No error, no failed test. Only comparing against a full rebuild exposes it.
- The lookback costs extra work (re-reading the last 6 hours of day 1), and `unique_key` makes that safe because re-read rows replace themselves instead of duplicating.

Build order for the example project:

```text
stg_customers        view         <- raw.customers
dim_customers        table        <- stg_customers
stg_orders           view         <- raw.orders
fct_orders           incremental  <- stg_orders
customer_revenue     table        <- dim_customers, fct_orders
```

## How this maps to dbt and Snowflake

| here | dbt | Snowflake |
|---|---|---|
| `-- config: ...` header | `{{ config(...) }}` block | |
| `ref()` / `source()` | same | fully qualified `database.schema.table` |
| `graph.topo_sort` | the DAG behind `dbt run` and `dbt ls` | task graphs (`CREATE TASK ... AFTER`) |
| `--select +model+` | node selection syntax | |
| `view` / `table` | same materializations | `CREATE OR REPLACE VIEW` / `TABLE AS` |
| `incremental` + `unique_key` (delete + insert) | `incremental_strategy='delete+insert'` or `'merge'` | `MERGE INTO ... USING ...` |
| `{{ watermark }}` with `lookback` | `where updated_at > (select max(updated_at) from {{ this }})` with a manual offset | Streams track changes without a watermark; Dynamic Tables refresh incrementally for you |
| `on_schema_change` | same option and values | |
| `--full-refresh` | same flag | |
| generic and singular tests | `dbt test` with the same four built-in tests | data metric functions, or tests run as SQL |
| `_imr_runs` log | `run_results.json` | `QUERY_HISTORY`, task history |

Moving to Snowflake: swap the DuckDB connection for `snowflake-connector-python`, replace delete + insert with `MERGE`, and the model files, DAG and tests stay the same.

## Project layout

```text
imr/
  project.py   load models, read config and test headers
  graph.py     dependencies, topological sort, cycle detection, selection
  template.py  ref/source/this/watermark/var and is_incremental() rendering
  runner.py    view, table and incremental builds, schema-change handling, run log
  checks.py    not_null, unique, accepted_values, relationships, singular tests
  seeds.py     deterministic raw data for day 1 and day 2
  demo.py      the side-by-side walkthrough
  cli.py       python -m imr
examples/shop/ 5 models and a singular test
tests/         91 tests
```

## Limits

- The template language is a small subset of Jinja: no macros, loops or packages. Anything else fails loudly instead of rendering wrong SQL.
- Incremental runs never delete rows that were deleted in the source. That is also true in dbt; use a full refresh or soft deletes.
- Models run one at a time. dbt runs independent models in parallel threads.

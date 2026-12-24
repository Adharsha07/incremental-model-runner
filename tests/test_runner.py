import pytest

from imr.project import ProjectError
from imr.runner import Runner, SchemaChangeError

STG = "select * from {{ source('raw', 'events') }}"
INC = """-- config: materialized=incremental, unique_key=id, watermark=updated_at
select id, val, updated_at from {{ ref('stg') }}
{% if is_incremental() %}
where updated_at > {{ watermark }}
{% endif %}
"""


def test_view_and_table(events, make_project):
    p = make_project({"stg": STG, "t": "-- config: materialized=table\nselect count(*) as n from {{ ref('stg') }}"})
    results = Runner(events, p).run()
    assert [r.mode for r in results] == ["view", "full"]
    assert events.execute("select n from analytics.t").fetchone()[0] == 3
    assert Runner(events, p).relation_type("stg") == "VIEW"


def test_first_incremental_run_is_full(events, make_project):
    p = make_project({"stg": STG, "inc": INC})
    r = Runner(events, p).run()[-1]
    assert r.mode == "full"
    assert r.rows_processed == 3
    assert r.watermark == "2026-01-01 12:00:00"


def test_incremental_processes_only_new_rows(events, make_project):
    p = make_project({"stg": STG, "inc": INC})
    runner = Runner(events, p)
    runner.run()
    events.execute("insert into raw.events values (4, 'd', '2026-01-02 09:00')")
    r = runner.run()[-1]
    assert r.mode == "incremental"
    assert r.rows_processed == 1
    assert r.rows_in_table == 4
    assert r.watermark == "2026-01-02 09:00:00"


def test_incremental_with_nothing_new(events, make_project):
    p = make_project({"stg": STG, "inc": INC})
    runner = Runner(events, p)
    runner.run()
    r = runner.run()[-1]
    assert r.rows_processed == 0
    assert r.rows_in_table == 3


def test_merge_replaces_changed_rows(events, make_project):
    p = make_project({"stg": "select * from {{ source('raw', 'events') }} qualify row_number() over (partition by id order by updated_at desc) = 1", "inc": INC})
    runner = Runner(events, p)
    runner.run()
    events.execute("insert into raw.events values (2, 'B2', '2026-01-03 00:00')")
    runner.run()
    assert events.execute("select id, val from analytics.inc order by id").fetchall() == [
        (1, "a"), (2, "B2"), (3, "c"),
    ]
    assert events.execute("select count(*) from analytics.inc where id = 2").fetchone()[0] == 1


def test_append_strategy_keeps_duplicates(events, make_project):
    sql = INC.replace("unique_key=id, ", "")
    p = make_project({"stg": STG, "inc": sql.replace("where updated_at > {{ watermark }}", "where updated_at >= {{ watermark }}")})
    runner = Runner(events, p)
    runner.run()
    runner.run()  # >= re-reads the last row; append keeps both copies
    assert events.execute("select count(*) from analytics.inc where id = 3").fetchone()[0] == 2


def test_full_refresh_rebuilds(events, make_project):
    p = make_project({"stg": STG, "inc": INC})
    runner = Runner(events, p)
    runner.run()
    events.execute("delete from raw.events where id = 1")
    assert runner.run()[-1].rows_in_table == 3  # incremental never deletes
    r = runner.run(full_refresh=True)[-1]
    assert r.mode == "full" and r.rows_in_table == 2


def test_late_rows_missed_without_lookback(events, make_project):
    p = make_project({"stg": STG, "inc": INC})
    runner = Runner(events, p)
    runner.run()
    events.execute("insert into raw.events values (9, 'late', '2026-01-01 11:30')")
    assert runner.run()[-1].rows_processed == 0


def test_late_rows_caught_with_lookback(events, make_project):
    p = make_project({"stg": STG, "inc": INC.replace("watermark=updated_at", "watermark=updated_at, lookback=1 hour")})
    runner = Runner(events, p)
    runner.run()
    events.execute("insert into raw.events values (9, 'late', '2026-01-01 11:30')")
    r = runner.run()[-1]
    # The window re-reads the last hour: late row 9 plus row 3 (12:00) again.
    assert r.rows_processed == 2
    assert r.rows_in_table == 4  # merge on id keeps row 3 once


def test_schema_change_fails_by_default(events, make_project):
    p = make_project({"stg": STG, "inc": INC})
    runner = Runner(events, p)
    runner.run()
    p.models["inc"].sql = INC.replace("select id, val, updated_at", "select id, val, updated_at, 1 as extra")
    events.execute("insert into raw.events values (4, 'd', '2026-01-02 09:00')")
    with pytest.raises(SchemaChangeError, match="extra"):
        runner.run(["inc"])


def test_schema_change_append_new_columns(events, make_project):
    p = make_project({"stg": STG, "inc": INC})
    runner = Runner(events, p)
    runner.run()
    p.models["inc"].sql = INC.replace("select id, val, updated_at", "select id, val, updated_at, 1 as extra")
    p.models["inc"].config["on_schema_change"] = "append_new_columns"
    events.execute("insert into raw.events values (4, 'd', '2026-01-02 09:00')")
    runner.run(["inc"])
    assert events.execute("select count(extra) from analytics.inc").fetchone()[0] == 1


def test_materialization_switch_view_to_table(events, make_project):
    p = make_project({"stg": STG, "m": "select 1 as x"})
    runner = Runner(events, p)
    runner.run()
    p.models["m"].config["materialized"] = "table"
    runner.run(["m"])
    assert runner.relation_type("m") == "BASE TABLE"
    p.models["m"].config["materialized"] = "view"
    runner.run(["m"])
    assert runner.relation_type("m") == "VIEW"


def test_view_to_incremental_switch(events, make_project):
    p = make_project({"stg": STG, "inc": "select * from {{ ref('stg') }}"})
    runner = Runner(events, p)
    runner.run()
    p.models["inc"].config.update({"materialized": "incremental", "unique_key": "id"})
    r = runner.run(["inc"])[0]
    assert r.mode == "full"
    assert runner.relation_type("inc") == "BASE TABLE"


def test_run_log(events, make_project):
    p = make_project({"stg": STG, "inc": INC})
    runner = Runner(events, p)
    runner.run()
    runner.run()
    log = events.execute("select run_id, model, mode from analytics._imr_runs order by run_id, model").fetchall()
    assert log == [(1, "inc", "full"), (1, "stg", "view"), (2, "inc", "incremental"), (2, "stg", "view")]


def test_select_runs_subset(events, make_project):
    p = make_project({"stg": STG, "inc": INC})
    results = Runner(events, p).run(["stg"])
    assert [r.model for r in results] == ["stg"]


def test_invalid_schema_name(events, make_project):
    p = make_project({"stg": STG})
    p.schema = "bad name"
    with pytest.raises(ProjectError):
        Runner(events, p)


def test_batch_temp_table_cleaned_up(events, make_project):
    p = make_project({"stg": STG, "inc": INC})
    runner = Runner(events, p)
    runner.run()
    runner.run()
    temps = events.execute("select count(*) from duckdb_tables() where temporary").fetchone()[0]
    assert temps == 0

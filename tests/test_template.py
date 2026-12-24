import pytest

from imr.project import ProjectError, parse_model
from imr.template import render, watermark_sql

INC = """-- config: materialized=incremental, unique_key=id, watermark=updated_at
select * from {{ ref('stg') }}
{% if is_incremental() %}
where updated_at > {{ watermark }}
{% endif %}
"""


def test_ref_and_source(make_project):
    p = make_project({"stg": "select * from {{ source('raw', 'events') }}", "m": "select * from {{ ref('stg') }}"})
    assert render(p.models["stg"], p) == "select * from raw.events"
    assert render(p.models["m"], p) == "select * from analytics.stg"


def test_custom_schema(make_project):
    p = make_project({"stg": "select 1", "m": "select * from {{ ref('stg') }}"}, schema="dev")
    assert render(p.models["m"], p) == "select * from dev.stg"


def test_incremental_branch(make_project):
    p = make_project({"stg": "select 1", "m": INC})
    full = render(p.models["m"], p, incremental=False)
    inc = render(p.models["m"], p, incremental=True)
    assert "where" not in full
    assert "where updated_at > (select coalesce(max(updated_at)" in inc
    assert "from analytics.m)" in inc


def test_else_branch(make_project):
    sql = "select 1 {% if is_incremental() %}as inc{% else %}as full{% endif %}"
    p = make_project({"m": sql})
    assert render(p.models["m"], p) == "select 1 as full"
    assert render(p.models["m"], p, incremental=True) == "select 1 as inc"


def test_this(make_project):
    p = make_project({"m": "select * from {{ this }}"})
    assert render(p.models["m"], p) == "select * from analytics.m"


def test_var(make_project):
    p = make_project({"m": "select * from t where d = '{{ var(\"day\") }}'"})
    assert render(p.models["m"], p, variables={"day": "2026-01-01"}) == "select * from t where d = '2026-01-01'"
    with pytest.raises(ProjectError):
        render(p.models["m"], p)


def test_header_and_semicolon_removed(make_project):
    p = make_project({"m": "-- config: materialized=table\n-- tests: unique(id)\nselect 1 as id;"})
    assert render(p.models["m"], p) == "select 1 as id"


def test_unsupported_syntax_rejected(make_project):
    p = make_project({"m": "select {{ dbt_utils.star('x') }}"})
    with pytest.raises(ProjectError, match="unsupported"):
        render(p.models["m"], p)


def test_watermark_lookback(make_project):
    p = make_project({"stg": "select 1", "m": INC.replace("watermark=updated_at", "watermark=updated_at, lookback=2 days")})
    assert "INTERVAL '2 days'" in watermark_sql(p.models["m"], "analytics.m")


@pytest.mark.parametrize("bad", ["2 days; drop table x", "forever", "1"])
def test_watermark_rejects_unsafe_lookback(bad):
    m = parse_model("m", f"-- config: materialized=incremental, unique_key=id, watermark=ts, lookback={bad}\nselect 1")
    with pytest.raises(ProjectError):
        watermark_sql(m, "analytics.m")


def test_watermark_needs_column():
    m = parse_model("m", "select 1")
    with pytest.raises(ProjectError):
        watermark_sql(m, "analytics.m")

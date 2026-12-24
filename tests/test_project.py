import pytest

from imr.project import (
    ProjectError,
    TestSpec,
    load_project,
    parse_config,
    parse_model,
    parse_tests,
)


def test_parse_config():
    assert parse_config("materialized=incremental, unique_key=id") == {
        "materialized": "incremental",
        "unique_key": "id",
    }


def test_parse_config_rejects_missing_equals():
    with pytest.raises(ProjectError):
        parse_config("materialized")


def test_parse_tests_all_kinds():
    specs = parse_tests(
        "not_null(id), unique(id), accepted_values(status: a|b), relationships(cid -> dim.id)"
    )
    assert specs == [
        TestSpec("not_null", "id"),
        TestSpec("unique", "id"),
        TestSpec("accepted_values", "status", values=("a", "b")),
        TestSpec("relationships", "cid", to_model="dim", to_column="id"),
    ]


def test_test_names_are_readable():
    assert TestSpec("unique", "id").name == "unique(id)"
    assert TestSpec("accepted_values", "s", values=("a", "b")).name == "accepted_values(s: a|b)"
    assert TestSpec("relationships", "c", to_model="m", to_column="id").name == "relationships(c -> m.id)"


@pytest.mark.parametrize(
    "text", ["bogus(id)", "not_null id", "accepted_values(status:)", "relationships(cid -> dim)"]
)
def test_parse_tests_rejects_bad_input(text):
    with pytest.raises(ProjectError):
        parse_tests(text)


def test_model_finds_refs_and_sources():
    m = parse_model(
        "m",
        "select * from {{ ref('b') }} join {{ref(\"a\")}} using (id) join {{ source('raw', 'x') }} using (id)",
    )
    assert m.refs == ["a", "b"]
    assert m.sources == [("raw", "x")]


def test_model_defaults():
    m = parse_model("m", "select 1")
    assert m.materialized == "view"
    assert m.unique_key is None
    assert m.lookback == "0 seconds"
    assert m.on_schema_change == "fail"


def test_strategy_defaults_follow_unique_key():
    keyed = parse_model("m", "-- config: materialized=incremental, unique_key=id\nselect 1 as id")
    plain = parse_model("m", "-- config: materialized=incremental\nselect 1 as id")
    assert keyed.strategy == "merge"
    assert plain.strategy == "append"


def test_header_lines_can_repeat():
    m = parse_model("m", "-- config: materialized=table\n-- config: x=1\n-- tests: unique(id)\n-- tests: not_null(id)\nselect 1")
    assert m.config == {"materialized": "table", "x": "1"}
    assert len(m.tests) == 2


@pytest.mark.parametrize(
    "header",
    [
        "materialized=snapshot",
        "materialized=incremental, incremental_strategy=merge",
        "materialized=incremental, incremental_strategy=upsert, unique_key=id",
        "materialized=incremental, unique_key=id, on_schema_change=ignore",
    ],
)
def test_invalid_configs_rejected(header):
    with pytest.raises(ProjectError):
        parse_model("m", f"-- config: {header}\nselect 1")


def test_watermark_placeholder_needs_column():
    with pytest.raises(ProjectError):
        parse_model("m", "-- config: materialized=incremental\nselect 1 where x > {{ watermark }}")


def test_load_example(example):
    assert set(example.models) == {"stg_customers", "stg_orders", "dim_customers", "fct_orders", "customer_revenue"}
    assert "assert_no_negative_amounts" in example.singular_tests
    assert example.relation("fct_orders") == "analytics.fct_orders"


def test_load_project_errors(tmp_path):
    with pytest.raises(ProjectError):
        load_project(tmp_path)
    (tmp_path / "models").mkdir()
    with pytest.raises(ProjectError):
        load_project(tmp_path)

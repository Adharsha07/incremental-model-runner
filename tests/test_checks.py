from imr import checks
from imr.project import TestSpec
from imr.runner import Runner

STG = "select * from {{ source('raw', 'events') }}"


def build(events, make_project, models, tests=None):
    p = make_project(models, tests)
    Runner(events, p).run()
    return p


def by_name(results):
    return {(r.model, r.name): r for r in results}


def test_passing_tests(events, make_project):
    p = build(events, make_project, {"m": "-- tests: not_null(id), unique(id), accepted_values(val: a|b|c)\n" + STG})
    results = checks.run_tests(events, p)
    assert len(results) == 3
    assert all(r.passed for r in results)


def test_not_null_failure(events, make_project):
    events.execute("insert into raw.events values (null, 'x', now())")
    p = build(events, make_project, {"m": "-- tests: not_null(id)\n" + STG})
    r = checks.run_tests(events, p)[0]
    assert not r.passed and r.failures == 1 and r.status == "FAIL"


def test_unique_failure_counts_duplicated_values(events, make_project):
    events.execute("insert into raw.events values (1, 'x', now()), (1, 'y', now()), (2, 'z', now())")
    p = build(events, make_project, {"m": "-- tests: unique(id)\n" + STG})
    assert checks.run_tests(events, p)[0].failures == 2  # ids 1 and 2


def test_unique_ignores_nulls(events, make_project):
    events.execute("insert into raw.events values (null, 'x', now()), (null, 'y', now())")
    p = build(events, make_project, {"m": "-- tests: unique(id)\n" + STG})
    assert checks.run_tests(events, p)[0].passed


def test_accepted_values_failure(events, make_project):
    p = build(events, make_project, {"m": "-- tests: accepted_values(val: a|b)\n" + STG})
    r = checks.run_tests(events, p)[0]
    assert r.failures == 1


def test_accepted_values_escapes_quotes():
    spec = TestSpec("accepted_values", "v", values=("it's",))
    sql = checks.build_test_sql(spec, "analytics.m", None)
    assert "'it''s'" in sql


def test_relationships(events, make_project):
    p = build(
        events,
        make_project,
        {
            "parent": "select 1 as id union all select 2",
            "child": "-- tests: relationships(id -> parent.id)\n" + STG,
        },
    )
    r = by_name(checks.run_tests(events, p))[("child", "relationships(id -> parent.id)")]
    assert r.failures == 1  # id 3 has no parent


def test_singular_tests(events, make_project):
    p = build(
        events,
        make_project,
        {"m": STG},
        tests={"no_c": "select * from {{ ref('m') }} where val = 'c';", "no_z": "select * from {{ ref('m') }} where val = 'z'"},
    )
    results = by_name(checks.run_tests(events, p))
    assert not results[("(singular)", "no_c")].passed
    assert results[("(singular)", "no_z")].passed


def test_run_tests_for_selected_models_skips_singular(events, make_project):
    p = build(events, make_project, {"m": "-- tests: unique(id)\n" + STG}, tests={"t": "select 1 where false"})
    results = checks.run_tests(events, p, ["m"])
    assert [r.model for r in results] == ["m"]


def test_unknown_kind_raises():
    import pytest

    with pytest.raises(ValueError):
        checks.build_test_sql(TestSpec("weird", "x"), "r", None)

"""Data tests on built models.

Each test is a query that returns the *bad* rows. Zero rows means pass.
This is exactly how dbt tests work, so the SQL here is a good reference for
what ``unique`` or ``relationships`` really check.
"""
from __future__ import annotations

from dataclasses import dataclass

import duckdb

from .project import Project, TestSpec


@dataclass
class TestResult:
    __test__ = False  # not a pytest test class
    name: str
    model: str
    passed: bool
    failures: int
    sql: str

    @property
    def status(self) -> str:
        return "PASS" if self.passed else "FAIL"


def _lit(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def build_test_sql(spec: TestSpec, relation: str, project: Project) -> str:
    c = spec.column
    if spec.kind == "not_null":
        return f"select * from {relation} where {c} is null"
    if spec.kind == "unique":
        return (
            f"select {c}, count(*) as n from {relation} where {c} is not null "
            f"group by {c} having count(*) > 1"
        )
    if spec.kind == "accepted_values":
        values = ", ".join(_lit(v) for v in spec.values)
        return f"select * from {relation} where {c} is not null and cast({c} as varchar) not in ({values})"
    if spec.kind == "relationships":
        parent = project.relation(spec.to_model)
        return (
            f"select child.* from {relation} as child left join {parent} as parent "
            f"on child.{c} = parent.{spec.to_column} "
            f"where child.{c} is not null and parent.{spec.to_column} is null"
        )
    raise ValueError(f"unknown test kind {spec.kind}")


def run_tests(con: duckdb.DuckDBPyConnection, project: Project, models: list[str] | None = None) -> list[TestResult]:
    from .template import REF_RE

    names = models if models is not None else list(project.models)
    results = []
    for name in names:
        model = project.models[name]
        for spec in model.tests:
            sql = build_test_sql(spec, project.relation(name), project)
            n = con.execute(f"select count(*) from ({sql})").fetchone()[0]
            results.append(TestResult(spec.name, name, n == 0, n, sql))
    if models is None:
        for test_name, raw in project.singular_tests.items():
            sql = REF_RE.sub(lambda m: project.relation(m.group(1)), raw).strip().rstrip(";")
            n = con.execute(f"select count(*) from ({sql})").fetchone()[0]
            results.append(TestResult(test_name, "(singular)", n == 0, n, sql))
    return results

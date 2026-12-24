"""Build models in DuckDB.

Three materializations, as in dbt:

- **view**: ``create or replace view``. Nothing is stored; the query runs
  every time someone reads it.
- **table**: ``create or replace table ... as``. Rebuilt from scratch on every run.
- **incremental**: built in full the first time, then only new or changed
  rows are processed. ``merge`` deletes target rows whose ``unique_key``
  appears in the new batch and inserts the batch (delete + insert);
  ``append`` just inserts.

Every run is logged in ``<schema>._imr_runs`` with the rows processed and
the watermark after the run, so you can see exactly what each run did.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass

import duckdb

from .graph import select
from .project import Model, Project, ProjectError
from .template import render


class SchemaChangeError(ProjectError):
    pass


@dataclass
class RunResult:
    model: str
    materialized: str
    mode: str  # view | full | incremental
    rows_processed: int | None  # rows produced by the model query this run
    rows_in_table: int | None
    watermark: str | None
    seconds: float
    sql: str = ""


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


class Runner:
    def __init__(self, con: duckdb.DuckDBPyConnection, project: Project, variables: dict | None = None):
        if not re.match(r"^[A-Za-z_]\w*$", project.schema):
            raise ProjectError(f"invalid schema name {project.schema!r}")
        self.con = con
        self.project = project
        self.variables = variables or {}
        self.con.execute(f"create schema if not exists {project.schema}")
        self.con.execute(
            f"""create table if not exists {project.schema}._imr_runs (
                run_id integer, model varchar, mode varchar, rows_processed bigint,
                rows_in_table bigint, watermark varchar, finished_at timestamp)"""
        )
        self._run_id = 0

    # -- helpers ---------------------------------------------------------
    def relation_exists(self, model_name: str) -> bool:
        row = self.con.execute(
            "select count(*) from information_schema.tables where table_schema = ? and table_name = ?",
            [self.project.schema, model_name],
        ).fetchone()
        return bool(row and row[0])

    def relation_type(self, model_name: str) -> str | None:
        row = self.con.execute(
            "select table_type from information_schema.tables where table_schema = ? and table_name = ?",
            [self.project.schema, model_name],
        ).fetchone()
        return row[0] if row else None

    def columns(self, relation: str) -> list[str]:
        return [r[0] for r in self.con.execute(f"describe {relation}").fetchall()]

    def count(self, relation: str) -> int:
        return self.con.execute(f"select count(*) from {relation}").fetchone()[0]

    def current_watermark(self, model: Model) -> str | None:
        if not model.watermark or not self.relation_exists(model.name):
            return None
        value = self.con.execute(
            f"select max({model.watermark}) from {self.project.relation(model.name)}"
        ).fetchone()[0]
        return None if value is None else str(value)

    def _drop_any(self, model_name: str) -> None:
        kind = self.relation_type(model_name)
        rel = self.project.relation(model_name)
        if kind == "VIEW":
            self.con.execute(f"drop view {rel}")
        elif kind is not None:
            self.con.execute(f"drop table {rel}")

    # -- materializations -------------------------------------------------
    def build(self, model: Model, full_refresh: bool = False) -> RunResult:
        start = time.perf_counter()
        rel = self.project.relation(model.name)
        kind = model.materialized
        if kind == "view":
            sql = render(model, self.project, False, self.variables)
            if self.relation_type(model.name) not in (None, "VIEW"):
                self._drop_any(model.name)
            self.con.execute(f"create or replace view {rel} as {sql}")
            result = RunResult(model.name, kind, "view", None, None, None, 0.0, sql)
        elif kind == "table":
            sql = render(model, self.project, False, self.variables)
            if self.relation_type(model.name) == "VIEW":
                self._drop_any(model.name)
            self.con.execute(f"create or replace table {rel} as {sql}")
            n = self.count(rel)
            result = RunResult(model.name, kind, "full", n, n, None, 0.0, sql)
        else:
            result = self._incremental(model, full_refresh)
        result.seconds = round(time.perf_counter() - start, 4)
        self._log(result)
        return result

    def _incremental(self, model: Model, full_refresh: bool) -> RunResult:
        rel = self.project.relation(model.name)
        exists = self.relation_type(model.name) == "BASE TABLE"
        if full_refresh or not exists:
            sql = render(model, self.project, False, self.variables)
            self._drop_any(model.name)
            self.con.execute(f"create table {rel} as {sql}")
            n = self.count(rel)
            return RunResult(model.name, "incremental", "full", n, n, self.current_watermark(model), 0.0, sql)

        sql = render(model, self.project, True, self.variables)
        batch = f"_imr_batch_{model.name}"
        self.con.execute(f"create or replace temp table {_q(batch)} as {sql}")
        try:
            self._handle_schema_change(model, rel, batch)
            processed = self.count(_q(batch))
            if model.strategy == "merge":
                key = model.unique_key
                self.con.execute(f"delete from {rel} where {key} in (select {key} from {_q(batch)})")
            self.con.execute(f"insert into {rel} by name select * from {_q(batch)}")
        finally:
            self.con.execute(f"drop table if exists {_q(batch)}")
        return RunResult(
            model.name, "incremental", "incremental", processed, self.count(rel),
            self.current_watermark(model), 0.0, sql,
        )

    def _handle_schema_change(self, model: Model, rel: str, batch: str) -> None:
        target_cols = self.columns(rel)
        batch_desc = self.con.execute(f"describe {_q(batch)}").fetchall()
        new = [(name, typ) for name, typ, *_ in batch_desc if name not in target_cols]
        if not new:
            return
        if model.on_schema_change == "fail":
            names = ", ".join(n for n, _ in new)
            raise SchemaChangeError(
                f"{model.name}: new column(s) {names}; set on_schema_change=append_new_columns "
                f"or run with --full-refresh"
            )
        for name, typ in new:
            self.con.execute(f"alter table {rel} add column {_q(name)} {typ}")

    def _log(self, r: RunResult) -> None:
        self.con.execute(
            f"insert into {self.project.schema}._imr_runs values (?, ?, ?, ?, ?, ?, now())",
            [self._run_id, r.model, r.mode, r.rows_processed, r.rows_in_table, r.watermark],
        )

    # -- public ------------------------------------------------------------
    def run(self, selectors: list[str] | None = None, full_refresh: bool = False) -> list[RunResult]:
        row = self.con.execute(f"select coalesce(max(run_id), 0) from {self.project.schema}._imr_runs").fetchone()
        self._run_id = row[0] + 1
        results = []
        for name in select(self.project, selectors):
            results.append(self.build(self.project.models[name], full_refresh))
        return results


def connect(path: str = ":memory:") -> duckdb.DuckDBPyConnection:
    return duckdb.connect(path)

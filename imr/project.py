"""Load SQL models from a folder.

A model is one ``.sql`` file. Its file name is the model name. Optional
header comments configure it, in the spirit of dbt's ``{{ config(...) }}``::

    -- config: materialized=incremental, unique_key=order_id, watermark=updated_at
    -- tests: not_null(order_id), unique(order_id)
    select ...

Refs (``{{ ref('stg_orders') }}``) and sources
(``{{ source('raw', 'orders') }}``) are found with regular expressions, so
the dependency graph is known before any SQL runs.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

REF_RE = re.compile(r"\{\{\s*ref\(\s*['\"]([A-Za-z_][\w]*)['\"]\s*\)\s*\}\}")
SOURCE_RE = re.compile(
    r"\{\{\s*source\(\s*['\"]([A-Za-z_]\w*)['\"]\s*,\s*['\"]([A-Za-z_]\w*)['\"]\s*\)\s*\}\}"
)
WATERMARK_USE_RE = re.compile(r"\{\{\s*watermark\s*\}\}")
HEADER_RE = re.compile(r"^\s*--\s*(config|tests)\s*:\s*(.*)$", re.IGNORECASE)

MATERIALIZATIONS = {"view", "table", "incremental"}
STRATEGIES = {"merge", "append"}
ON_SCHEMA_CHANGE = {"fail", "append_new_columns"}


class ProjectError(ValueError):
    """Raised for a badly written model or project."""


@dataclass(frozen=True)
class TestSpec:
    __test__ = False  # not a pytest test class
    kind: str  # not_null | unique | accepted_values | relationships
    column: str
    values: tuple[str, ...] = ()
    to_model: str = ""
    to_column: str = ""

    @property
    def name(self) -> str:
        if self.kind == "relationships":
            return f"relationships({self.column} -> {self.to_model}.{self.to_column})"
        if self.kind == "accepted_values":
            return f"accepted_values({self.column}: {'|'.join(self.values)})"
        return f"{self.kind}({self.column})"


@dataclass
class Model:
    name: str
    sql: str
    config: dict[str, str] = field(default_factory=dict)
    tests: list[TestSpec] = field(default_factory=list)
    path: Path | None = None

    @property
    def refs(self) -> list[str]:
        return sorted(set(REF_RE.findall(self.sql)))

    @property
    def sources(self) -> list[tuple[str, str]]:
        return sorted(set(SOURCE_RE.findall(self.sql)))

    @property
    def materialized(self) -> str:
        return self.config.get("materialized", "view")

    @property
    def unique_key(self) -> str | None:
        return self.config.get("unique_key")

    @property
    def watermark(self) -> str | None:
        return self.config.get("watermark")

    @property
    def lookback(self) -> str:
        return self.config.get("lookback", "0 seconds")

    @property
    def strategy(self) -> str:
        default = "merge" if self.unique_key else "append"
        return self.config.get("incremental_strategy", default)

    @property
    def on_schema_change(self) -> str:
        return self.config.get("on_schema_change", "fail")


@dataclass
class Project:
    models: dict[str, Model]
    singular_tests: dict[str, str] = field(default_factory=dict)
    schema: str = "analytics"

    def relation(self, model_name: str) -> str:
        return f"{self.schema}.{model_name}"


def parse_config(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise ProjectError(f"config entry {part!r} must look like key=value")
        key, value = (s.strip() for s in part.split("=", 1))
        out[key] = value
    return out


def _split_top_level(text: str) -> list[str]:
    """Split on commas that are not inside parentheses."""
    parts, depth, cur = [], 0, []
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return [p.strip() for p in parts if p.strip()]


TEST_RE = re.compile(r"^(\w+)\((.*)\)$")


def parse_tests(text: str) -> list[TestSpec]:
    specs = []
    for item in _split_top_level(text):
        m = TEST_RE.match(item)
        if not m:
            raise ProjectError(f"cannot read test {item!r}")
        kind, arg = m.group(1), m.group(2).strip()
        if kind in ("not_null", "unique"):
            specs.append(TestSpec(kind, arg))
        elif kind == "accepted_values":
            col, _, vals = arg.partition(":")
            values = tuple(v.strip() for v in vals.split("|") if v.strip())
            if not values:
                raise ProjectError(f"accepted_values needs values: {item!r}")
            specs.append(TestSpec(kind, col.strip(), values=values))
        elif kind == "relationships":
            col, _, target = arg.partition("->")
            to_model, _, to_col = target.strip().partition(".")
            if not to_model or not to_col:
                raise ProjectError(f"relationships needs 'col -> model.col': {item!r}")
            specs.append(TestSpec(kind, col.strip(), to_model=to_model, to_column=to_col))
        else:
            raise ProjectError(f"unknown test type {kind!r}")
    return specs


def parse_model(name: str, sql: str, path: Path | None = None) -> Model:
    config: dict[str, str] = {}
    tests: list[TestSpec] = []
    for line in sql.splitlines():
        m = HEADER_RE.match(line)
        if not m:
            continue
        if m.group(1).lower() == "config":
            config.update(parse_config(m.group(2)))
        else:
            tests.extend(parse_tests(m.group(2)))
    model = Model(name, sql, config, tests, path)
    validate(model)
    return model


def validate(model: Model) -> None:
    if model.materialized not in MATERIALIZATIONS:
        raise ProjectError(f"{model.name}: materialized must be one of {sorted(MATERIALIZATIONS)}")
    if model.materialized == "incremental":
        if model.strategy not in STRATEGIES:
            raise ProjectError(f"{model.name}: incremental_strategy must be one of {sorted(STRATEGIES)}")
        if model.strategy == "merge" and not model.unique_key:
            raise ProjectError(f"{model.name}: merge needs a unique_key")
        if model.on_schema_change not in ON_SCHEMA_CHANGE:
            raise ProjectError(f"{model.name}: on_schema_change must be one of {sorted(ON_SCHEMA_CHANGE)}")
        if WATERMARK_USE_RE.search(model.sql) and not model.watermark:
            raise ProjectError(f"{model.name}: uses {{{{ watermark }}}} but has no watermark column")


def load_project(path: str | Path, schema: str = "analytics") -> Project:
    root = Path(path)
    model_dir = root / "models"
    if not model_dir.is_dir():
        raise ProjectError(f"{root} has no models/ folder")
    models = {}
    for file in sorted(model_dir.glob("*.sql")):
        models[file.stem] = parse_model(file.stem, file.read_text(encoding="utf-8"), file)
    if not models:
        raise ProjectError(f"no .sql models in {model_dir}")
    tests = {}
    test_dir = root / "tests"
    if test_dir.is_dir():
        tests = {f.stem: f.read_text(encoding="utf-8") for f in sorted(test_dir.glob("*.sql"))}
    return Project(models, tests, schema)

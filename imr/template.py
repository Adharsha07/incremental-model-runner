"""Render model SQL: a tiny subset of dbt's Jinja.

Supported:

- ``{{ ref('model') }}``           -> the model's relation, e.g. analytics.model
- ``{{ source('raw', 'orders') }}`` -> raw.orders
- ``{{ this }}``                    -> the model's own relation
- ``{{ watermark }}``               -> the high-water mark of an incremental model,
                                       minus its lookback window
- ``{{ var('name') }}``             -> a value passed in at run time
- ``{% if is_incremental() %} ... {% else %} ... {% endif %}``

``is_incremental()`` is true only when the model is incremental, its table
already exists and this is not a full refresh: the same rule dbt uses.
"""
from __future__ import annotations

import re

from .project import REF_RE, SOURCE_RE, Model, Project, ProjectError

IF_RE = re.compile(
    r"\{%-?\s*if\s+is_incremental\(\)\s*-?%\}(.*?)(?:\{%-?\s*else\s*-?%\}(.*?))?\{%-?\s*endif\s*-?%\}",
    re.DOTALL,
)
THIS_RE = re.compile(r"\{\{\s*this\s*\}\}")
WATERMARK_RE = re.compile(r"\{\{\s*watermark\s*\}\}")
VAR_RE = re.compile(r"\{\{\s*var\(\s*['\"](\w+)['\"]\s*\)\s*\}\}")
LEFTOVER_RE = re.compile(r"\{\{.*?\}\}|\{%.*?%\}", re.DOTALL)
SAFE_INTERVAL_RE = re.compile(r"^\d+\s+(second|minute|hour|day|week|month)s?$", re.IGNORECASE)


def watermark_sql(model: Model, relation: str) -> str:
    """SQL for 'everything newer than this' with an optional lookback."""
    if not model.watermark:
        raise ProjectError(f"{model.name}: {{{{ watermark }}}} needs a watermark column")
    lookback = model.lookback.strip()
    if not SAFE_INTERVAL_RE.match(lookback):
        raise ProjectError(f"{model.name}: lookback {lookback!r} must look like '2 days'")
    col = model.watermark
    return (
        f"(select coalesce(max({col}), TIMESTAMP '1900-01-01') - INTERVAL '{lookback}' "
        f"from {relation})"
    )


def render(
    model: Model,
    project: Project,
    incremental: bool = False,
    variables: dict[str, str] | None = None,
) -> str:
    variables = variables or {}
    relation = project.relation(model.name)

    def pick_branch(m: re.Match) -> str:
        return m.group(1) if incremental else (m.group(2) or "")

    sql = IF_RE.sub(pick_branch, model.sql)
    sql = REF_RE.sub(lambda m: project.relation(m.group(1)), sql)
    sql = SOURCE_RE.sub(lambda m: f"{m.group(1)}.{m.group(2)}", sql)
    sql = THIS_RE.sub(relation, sql)
    if WATERMARK_RE.search(sql):
        sql = WATERMARK_RE.sub(watermark_sql(model, relation), sql)

    def var(m: re.Match) -> str:
        if m.group(1) not in variables:
            raise ProjectError(f"{model.name}: var({m.group(1)!r}) was not provided")
        return str(variables[m.group(1)])

    sql = VAR_RE.sub(var, sql)
    leftover = LEFTOVER_RE.search(sql)
    if leftover:
        raise ProjectError(f"{model.name}: unsupported template syntax {leftover.group(0)!r}")
    # Drop the header comments and a trailing semicolon so the SQL can be wrapped.
    lines = [ln for ln in sql.splitlines() if not re.match(r"^\s*--\s*(config|tests)\s*:", ln, re.I)]
    return "\n".join(lines).strip().rstrip(";").strip()

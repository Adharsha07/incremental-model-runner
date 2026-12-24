"""Command line interface: ``python -m imr <command>``."""
from __future__ import annotations

import argparse
import sys

import duckdb

from . import seeds
from .checks import run_tests
from .demo import EXAMPLE, format_report, run_demo
from .graph import parents, topo_sort
from .project import ProjectError, load_project
from .runner import Runner, connect
from .template import render


def cmd_dag(args) -> int:
    project = load_project(args.project)
    par = parents(project)
    for name in topo_sort(project):
        m = project.models[name]
        deps = ", ".join(par[name] + [f"{s}.{t}" for s, t in m.sources]) or "-"
        print(f"{name:<20} {m.materialized:<12} <- {deps}")
    return 0


def cmd_compile(args) -> int:
    project = load_project(args.project)
    if args.model not in project.models:
        print(f"no model named {args.model!r}", file=sys.stderr)
        return 2
    print(render(project.models[args.model], project, incremental=args.incremental))
    return 0


def cmd_seed(args) -> int:
    con = connect(args.db)
    n = seeds.load(con, args.batch)
    print(f"loaded {n} order rows ({args.batch}) into {args.db}")
    return 0


def cmd_run(args) -> int:
    con = connect(args.db)
    runner = Runner(con, load_project(args.project))
    for r in runner.run(args.select, full_refresh=args.full_refresh):
        processed = "-" if r.rows_processed is None else r.rows_processed
        print(f"{r.model:<20} {r.materialized:<12} {r.mode:<12} processed={processed} ({r.seconds:.3f}s)")
    return 0


def cmd_test(args) -> int:
    con = connect(args.db)
    results = run_tests(con, load_project(args.project))
    for t in results:
        extra = "" if t.passed else f" ({t.failures} bad rows)"
        print(f"{t.status}  {t.model:<20} {t.name}{extra}")
    failed = sum(not t.passed for t in results)
    print(f"\n{len(results) - failed} passed, {failed} failed")
    return 1 if failed else 0


def cmd_demo(args) -> int:
    print(format_report(run_demo()))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="imr", description="dbt-style incremental model runner on DuckDB")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def add(name, func, help_, db=True, project=True):
        p = sub.add_parser(name, help=help_)
        if project:
            p.add_argument("--project", default=str(EXAMPLE), help="project folder with models/")
        if db:
            p.add_argument("--db", default="warehouse.duckdb", help="DuckDB file")
        p.set_defaults(func=func)
        return p

    add("dag", cmd_dag, "show build order and dependencies", db=False)
    c = add("compile", cmd_compile, "print a model's rendered SQL", db=False)
    c.add_argument("model")
    c.add_argument("--incremental", action="store_true", help="render the incremental branch")
    s = add("seed", cmd_seed, "load example raw data", project=False)
    s.add_argument("--batch", choices=["day1", "day2"], default="day1")
    r = add("run", cmd_run, "build models")
    r.add_argument("--select", nargs="*", help="models, with + for upstream/downstream")
    r.add_argument("--full-refresh", action="store_true", help="rebuild incremental models from scratch")
    add("test", cmd_test, "run data tests")
    add("demo", cmd_demo, "full + incremental + late data walkthrough in memory", db=False, project=False)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ProjectError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except duckdb.Error as exc:
        first = str(exc).splitlines()[0]
        print(f"database error: {first} (did you run 'seed' and 'run' first?)", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

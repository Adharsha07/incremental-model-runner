"""The dependency graph between models.

An edge ``a -> b`` means model ``b`` selects from ``ref('a')``, so ``a``
must be built first. A topological sort gives a safe build order; a cycle
makes the project impossible to build and is reported with its path.
"""
from __future__ import annotations

from .project import Project, ProjectError


class CycleError(ProjectError):
    pass


def parents(project: Project) -> dict[str, list[str]]:
    out = {}
    for name, model in project.models.items():
        missing = [r for r in model.refs if r not in project.models]
        if missing:
            raise ProjectError(f"{name} refers to unknown model(s): {', '.join(missing)}")
        out[name] = model.refs
    return out


def children(project: Project) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {n: [] for n in project.models}
    for name, ps in parents(project).items():
        for p in ps:
            out[p].append(name)
    return {k: sorted(v) for k, v in out.items()}


def topo_sort(project: Project) -> list[str]:
    """Kahn's algorithm. Ties are broken alphabetically so order is stable."""
    par = parents(project)
    remaining = {n: set(ps) for n, ps in par.items()}
    order: list[str] = []
    ready = sorted(n for n, ps in remaining.items() if not ps)
    while ready:
        node = ready.pop(0)
        order.append(node)
        for n in sorted(remaining):
            if node in remaining[n]:
                remaining[n].discard(node)
                if not remaining[n] and n not in order and n not in ready:
                    ready.append(n)
        ready.sort()
        remaining.pop(node, None)
    if len(order) != len(par):
        raise CycleError("dependency cycle: " + " -> ".join(find_cycle(par)))
    return order


def find_cycle(par: dict[str, list[str]]) -> list[str]:
    """Return one cycle as a path that starts and ends on the same model."""
    WHITE, GREY, BLACK = 0, 1, 2
    color = {n: WHITE for n in par}
    stack: list[str] = []

    def visit(n: str) -> list[str] | None:
        color[n] = GREY
        stack.append(n)
        for p in par[n]:
            if color[p] == GREY:
                return stack[stack.index(p):] + [p]
            if color[p] == WHITE:
                found = visit(p)
                if found:
                    return found
        stack.pop()
        color[n] = BLACK
        return None

    for n in sorted(par):
        if color[n] == WHITE:
            found = visit(n)
            if found:
                return list(reversed(found))
    return []


def _walk(start: str, edges: dict[str, list[str]]) -> set[str]:
    seen: set[str] = set()
    todo = [start]
    while todo:
        n = todo.pop()
        for m in edges[n]:
            if m not in seen:
                seen.add(m)
                todo.append(m)
    return seen


def select(project: Project, selectors: list[str] | None) -> list[str]:
    """Pick models with dbt-like selectors, returned in build order.

    ``name`` selects one model, ``+name`` adds everything upstream,
    ``name+`` adds everything downstream, ``+name+`` does both.
    """
    order = topo_sort(project)
    if not selectors:
        return order
    par, chi = parents(project), children(project)
    chosen: set[str] = set()
    for sel in selectors:
        up, down = sel.startswith("+"), sel.endswith("+")
        name = sel.strip("+")
        if name not in project.models:
            raise ProjectError(f"no model named {name!r}")
        chosen.add(name)
        if up:
            chosen |= _walk(name, par)
        if down:
            chosen |= _walk(name, chi)
    return [n for n in order if n in chosen]

import pytest

from imr.graph import CycleError, children, find_cycle, parents, select, topo_sort
from imr.project import ProjectError


def test_example_build_order(example):
    order = topo_sort(example)
    assert order.index("stg_orders") < order.index("fct_orders") < order.index("customer_revenue")
    assert order.index("dim_customers") < order.index("customer_revenue")


def test_topo_sort_is_stable(make_project):
    p = make_project({"b": "select 1", "a": "select 1", "c": "select * from {{ ref('a') }}"})
    assert topo_sort(p) == ["a", "b", "c"]


def test_parents_and_children(example):
    assert parents(example)["customer_revenue"] == ["dim_customers", "fct_orders"]
    assert children(example)["stg_orders"] == ["fct_orders"]


def test_unknown_ref(make_project):
    p = make_project({"a": "select * from {{ ref('missing') }}"})
    with pytest.raises(ProjectError, match="missing"):
        topo_sort(p)


def test_cycle_detected_with_path(make_project):
    p = make_project(
        {
            "a": "select * from {{ ref('c') }}",
            "b": "select * from {{ ref('a') }}",
            "c": "select * from {{ ref('b') }}",
        }
    )
    with pytest.raises(CycleError) as exc:
        topo_sort(p)
    msg = str(exc.value)
    assert "a" in msg and "b" in msg and "c" in msg


def test_find_cycle_returns_closed_path():
    path = find_cycle({"x": ["y"], "y": ["x"], "z": []})
    assert path[0] == path[-1]
    assert set(path) == {"x", "y"}


def test_find_cycle_none():
    assert find_cycle({"x": [], "y": ["x"]}) == []


def test_self_reference_is_a_cycle(make_project):
    p = make_project({"a": "select * from {{ ref('a') }}"})
    with pytest.raises(CycleError):
        topo_sort(p)


def test_select_all_when_empty(example):
    assert select(example, None) == topo_sort(example)


def test_select_single(example):
    assert select(example, ["fct_orders"]) == ["fct_orders"]


def test_select_upstream(example):
    assert select(example, ["+fct_orders"]) == ["stg_orders", "fct_orders"]


def test_select_downstream(example):
    assert select(example, ["stg_orders+"]) == ["stg_orders", "fct_orders", "customer_revenue"]


def test_select_both_ways(example):
    assert set(select(example, ["+fct_orders+"])) == {"stg_orders", "fct_orders", "customer_revenue"}


def test_select_unknown(example):
    with pytest.raises(ProjectError):
        select(example, ["nope"])

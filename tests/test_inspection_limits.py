from __future__ import annotations

from itertools import count

import pytest

from slyme.inspection import inspect
from slyme.inspection.common import COMMON_INSPECTION_TREE_RULES
from slyme.tree import TreeAux, TreeHandler, TreeKey, TreeResolver, TreeRules
from slyme.tree.common import DATA_RULES


@pytest.mark.parametrize(
    "kwargs",
    [
        {"budget": 0},
        {"max_depth": -1},
        {"resolver": TreeResolver(lambda value, aux: False, takes_aux=True)},
    ],
)
def test_invalid_limits_and_path_sensitive_resolution_are_rejected(kwargs):
    with pytest.raises(ValueError):
        inspect([], rules=DATA_RULES, **kwargs)


def test_deep_chain_and_back_edge_use_no_recursion():
    root = []
    tail = root
    for _ in range(5000):
        nested = []
        tail.append(nested)
        tail = nested
    tail.append(root)
    graph = inspect(root, rules=DATA_RULES)
    index = graph["root"]
    for _ in range(5001):
        index = graph["objects"][index]["children"][0]["value"]
    assert index == graph["root"]


def test_depth_uses_shortest_route_and_marks_only_omitted_children():
    shared = [42]
    graph = inspect(
        [[shared], shared, [], object()],
        rules=COMMON_INSPECTION_TREE_RULES,
        max_depth=2,
    )
    objects = graph["objects"]
    indirect, direct, empty, leaf = objects[0]["children"]
    assert objects[indirect["value"]]["children"][0]["value"] == direct["value"]
    assert objects[objects[direct["value"]]["children"][0]["value"]]["value"] == 42
    assert objects[empty["value"]]["children"] == []
    assert "children" not in objects[leaf["value"]]
    # At the boundary the nested sequence keys, but not their scalar
    # siblings, have children that would require another level.
    truncated = [obj for obj in objects if "truncated" in obj]
    assert (
        truncated
        == [
            {
                "type": "slyme.tree.sequence_key",
                "children": [],
                "truncated": "max_depth",
            }
        ]
        * 2
    )
    assert "truncated" not in inspect([], rules=DATA_RULES, max_depth=0)["objects"][0]


@pytest.mark.parametrize(
    "limits, reason, consumed",
    [
        ({"max_depth": 0}, "max_depth", 1),
        ({"budget": 5}, "budget", 3),
    ],
)
def test_infinite_children_stop_at_first_omission(limits, reason, consumed):
    calls = []

    def children():
        for index in count():
            calls.append(index)
            assert len(calls) <= consumed
            yield index

    rules = TreeRules({list: TreeHandler(lambda _: (children(), TreeAux()), None)})
    objects = inspect([], rules=rules, **limits)["objects"]
    assert len(calls) == consumed
    assert objects[0]["truncated"] == reason
    assert len(objects[0]["children"]) == consumed - 1


@pytest.mark.parametrize("self_reference", [False, True])
def test_budget_counts_edges_but_shared_targets_only_once(self_reference):
    source = TreeKey()
    shared = source if self_reference else TreeKey()
    budget = 3 if self_reference else 4

    def flatten(obj):
        if obj is source:
            return (shared, shared), TreeAux(children_keys=(shared, shared))
        return (), TreeAux()

    rules = TreeRules({TreeKey: TreeHandler(flatten, None)})
    full = inspect(source, rules=rules, budget=budget)["objects"]
    assert len(full) + len(full[0]["children"]) == budget
    assert all("truncated" not in item for item in full)
    partial = inspect(source, rules=rules, budget=budget - 1)["objects"]
    assert partial[0]["truncated"] == "budget"
    assert partial[0]["children"] == full[0]["children"][:1]

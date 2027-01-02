from __future__ import annotations

from dataclasses import dataclass

from hypothesis import given, settings
from hypothesis import strategies as st

from slyme.inspection import inspect
from slyme.tree import TreeAux, TreeHandler, TreeKey, TreeRules


@dataclass(frozen=True, eq=False)
class Vertex(TreeKey):
    index: int


@settings(max_examples=300, deadline=None, derandomize=True)
@given(
    rows=st.lists(
        st.lists(st.tuples(st.integers(0, 3), st.integers(0, 3)), max_size=4),
        min_size=4,
        max_size=4,
    ),
    max_depth=st.one_of(st.none(), st.integers(0, 3)),
    budget=st.one_of(st.none(), st.integers(1, 25)),
)
def test_reachable_structure_and_truncation(rows, max_depth, budget):
    vertices = [Vertex(index) for index in range(4)]
    expanded = []

    def flatten(vertex):
        expanded.append(vertex.index)
        edges = rows[vertex.index]
        return (
            [vertices[value] for _, value in edges],
            TreeAux(children_keys=tuple(vertices[key] for key, _ in edges)),
        )

    graph = inspect(
        vertices[0],
        rules=TreeRules({Vertex: TreeHandler(flatten, None)}),
        max_depth=max_depth,
        budget=budget,
    )
    objects = graph["objects"]
    assert len(objects) == len(expanded) == len(set(expanded))
    assert expanded[graph["root"]] == 0
    size = len(objects) + sum(len(obj["children"]) for obj in objects)
    if budget is not None:
        assert size <= budget

    # Compute shortest paths in the returned graph independently of discovery order.
    distance = {graph["root"]: 0}
    for _ in objects:
        for index, depth in list(distance.items()):
            for edge in objects[index]["children"]:
                for target in (edge["key"], edge["value"]):
                    distance[target] = min(
                        distance.get(target, len(objects)), depth + 1
                    )
    assert set(distance) == set(range(len(objects)))
    for index, obj in enumerate(objects):
        expected = rows[expanded[index]]
        actual = [(expanded[e["key"]], expanded[e["value"]]) for e in obj["children"]]
        assert actual == expected[: len(actual)]
        if actual == expected:
            assert "truncated" not in obj
        elif max_depth is not None and distance[index] == max_depth:
            assert not actual and obj["truncated"] == "max_depth"
        else:
            assert obj["truncated"] == "budget"
            assert budget is not None and size + 3 > budget

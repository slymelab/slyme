from __future__ import annotations

from typing_extensions import assert_type

from slyme.context import Context
from slyme.inspection import InspectionChild, InspectionGraph, InspectionObject, inspect
from slyme.tree import TreeResolver, TreeRules


def check_inspection_types(ctx: Context, value: object) -> None:
    rules: TreeRules = ctx.get("$.inspection.tree_rules").resolve(ctx.scope)
    graph = inspect(
        value,
        rules=rules,
        resolver=TreeResolver(lambda _: False),
        budget=100,
        max_depth=2,
    )
    assert_type(graph, InspectionGraph)
    assert_type(graph["root"], int)
    root = graph["objects"][graph["root"]]
    assert_type(root, InspectionObject)
    if "type" in root:
        assert_type(root["type"], str)
    if "value" in root:
        assert_type(root["value"], object)
    opaque: InspectionObject = {}
    assert_type(opaque, InspectionObject)
    if "children" in root:
        for edge in root["children"]:
            assert_type(edge, InspectionChild)
            assert_type(edge["key"], int)
            assert_type(edge["value"], int)

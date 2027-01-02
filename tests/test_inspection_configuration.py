from __future__ import annotations

from slyme.context import Context, Identity, ScopeBinding, leaf
from slyme.inspection import inspect
from slyme.inspection.common import COMMON_INSPECTION_TREE_RULES
from slyme.node import auto, node
from slyme.node.inspection import NODE_INSPECTION_TREE_RULES
from slyme.tree import TreeAux, TreeHandler, TreeRules, flatten_one


def test_framework_rules_are_explicit_and_work_without_a_context():
    marker = auto("missing")
    assert "children" not in inspect(marker, rules=TreeRules())["objects"][0]
    rules = TreeRules.merge((NODE_INSPECTION_TREE_RULES, COMMON_INSPECTION_TREE_RULES))
    objects = inspect(marker, rules=rules)["objects"]
    assert objects[0]["type"] == "slyme.auto"
    assert objects[objects[0]["children"][0]["value"]]["value"] == "missing"


def test_root_owned_rules_and_scoped_contributions_are_independent():
    class Box:
        pass

    def rules(label):
        return TreeRules({Box: TreeHandler(lambda _: ((label,), TreeAux()), None)})

    root, other = Context(), Context()
    try:
        compose = root.get("$.inspection.tree_rules")
        assert compose is not other.get("$.inspection.tree_rules")
        assert list(root.keys("$.inspection")) == ["tree_rules"]
        left_id, right_id = Identity(), Identity()
        left = root.derive()
        compose.bind(left.scope, left_id)
        right = root.derive()
        compose.bind(right.scope, right_id)
        joined = root.derive()
        compose.bind(joined.scope, ScopeBinding((Identity(), left_id, right_id)))
        left.effect(lambda: compose.register(left.scope, rules("first")))
        right.effect(lambda: compose.register(right.scope, rules("second")))
        snapshot = compose.resolve(joined.scope)
        assert Box not in compose.resolve(root.scope).handlers
        assert Box not in root.get("$.tree.data.rules").resolve(joined.scope).handlers
        left.dispose()
        remaining = compose.resolve(joined.scope)
        assert Box not in compose.resolve(left.scope).handlers
        blocked = root.derive()
        compose.bind(blocked.scope, ScopeBinding(blocked=True))
        assert not compose.resolve(blocked.scope).handlers
    finally:
        root.dispose()
        other.dispose()
    for snapshot_rules, expected in ((snapshot, "first"), (remaining, "second")):
        graph = inspect(Box(), rules=snapshot_rules)
        assert any(record.get("value") == expected for record in graph["objects"])


def test_scoped_redaction_changes_only_inspection_not_auto_or_data_leaves():
    ctx = Context()
    try:
        ctx.declare({"input": leaf()})
        ctx.set("input", "value")
        child = ctx.derive()
        provider = ctx.get("$.inspection.tree_rules")
        defaults = provider.resolve(ctx.scope)
        aux = TreeAux(metadata={"type_name": "example.redacted"})
        override = TreeRules({str: TreeHandler(lambda _: ((), aux), None)})
        remove = child.effect(lambda: provider.register(child.scope, override))
        rules = provider.resolve(child.scope)
        assert inspect("input", rules=rules)["objects"] == [
            {"type": "example.redacted", "children": []}
        ]
        assert inspect("input", rules=defaults)["objects"][0]["value"] == "input"
        data = child.get("$.tree.data.rules").resolve(child.scope)
        assert flatten_one("input", rules=data) is None
        assert node(lambda x: x).auto_partial(x="input")(child) == "value"
        remove()
        assert provider.resolve(child.scope).handlers[str] is defaults.handlers[str]
    finally:
        ctx.dispose()

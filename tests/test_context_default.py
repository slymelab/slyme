from __future__ import annotations

import asyncio
from dataclasses import dataclass

import pytest

from slyme.context import Context, Identity, ScopeBinding, leaf
from slyme.context.core import ContextPathError
from slyme.execution import await_result
from slyme.node import auto, node
from slyme.node.eval import eval_tree
from slyme.node.inspection import NODE_INSPECTION_TREE_RULES
from slyme.tree import AttributeKey, TreeAux, TreeHandler, TreeRules
from slyme.tree import flatten as tree_flatten
from slyme.tree import iter as iter_leaves
from slyme.tree.common import DATA_RULES


@dataclass
class Box:
    value: object


BOX_HANDLER = TreeHandler(
    lambda box: ((box.value,), TreeAux()),
    lambda items, _: Box(next(iter(items))),
)


def test_rule_definitions_support_inspection_without_a_context() -> None:
    @node(inject_ctx=True)
    def echo(ctx, *, value):
        return value

    graph = echo.partial(value=42)
    rules = TreeRules.merge((NODE_INSPECTION_TREE_RULES, DATA_RULES))
    assert list(iter_leaves([graph], rules=rules)) == [graph.func, 42, True, None]
    assert list(iter_leaves([graph], rules=DATA_RULES)) == [graph]


def test_defaults_are_root_owned_and_forks_do_not_install_again() -> None:
    left, right = Context(), Context()
    baseline = tuple(left._lifecycle._effects)
    child = left.fork()
    for path in ("$.tree.data.rules", "$.inspection.tree_rules", "$.eval.handlers"):
        assert child.get(path) is left.get(path)
        assert left.get(path) is not right.get(path)
    assert not child._lifecycle._effects
    assert tuple(left._lifecycle._effects) == (*baseline, left._children[child])
    data = left.get("$.tree.data.rules")
    child.effect(lambda: data.register(child.scope, TreeRules({Box: BOX_HANDLER})))
    assert Box in data.resolve(left.scope).handlers
    assert Box not in right.get("$.tree.data.rules").resolve(right.scope).handlers
    child.dispose()
    assert Box not in data.resolve(left.scope).handlers
    retained = [
        left.get(path)
        for path in ("$.tree.data.rules", "$.inspection.tree_rules", "$.eval.handlers")
    ]
    left.dispose()
    assert all(not tuple(compose.layers(left.scope)) for compose in retained)
    assert not left._store._entries
    assert all(not usage.viewers for usage in left._store._scope_usages.values())
    right.dispose()


def test_shared_providers_allow_independent_tree_and_evaluator_contributions() -> None:
    root = Context()
    rules, evaluators = root.get("$.tree.data.rules"), root.get("$.eval.handlers")
    child = root.derive()
    rules.bind(child.scope, ScopeBinding(blocked=True))
    evaluators.bind(child.scope, ScopeBinding(blocked=True))
    child.declare({"value": leaf()})
    child.set("value", 7)
    assert child.get("$.tree.data.rules") is rules
    assert child.get("$.eval.handlers") is evaluators
    assert not rules.resolve(child.scope).handlers
    assert not evaluators.resolve(child.scope)
    child.effect(lambda: rules.register(child.scope, rules.resolve(root.scope)))
    assert node(lambda: 7).to("value")(child) == 7
    field = "value"
    with pytest.raises(TypeError, match="leaf type str"):
        eval_tree(child, [field])
    child.effect(
        lambda: evaluators.register(child.scope, evaluators.resolve(root.scope))
    )
    assert eval_tree(child, [field]) == [7]
    root.dispose()


def test_rule_composition_uses_identity_routes_and_rejects_duplicate_types_in_one_layer() -> (
    None
):
    root = Context()
    rules = root.get("$.tree.data.rules")
    left_id, right_id = Identity(), Identity()
    left = root.derive()
    rules.bind(left.scope, left_id)
    right = root.derive()
    rules.bind(right.scope, right_id)
    joined = root.derive()
    rules.bind(joined.scope, ScopeBinding((Identity(), left_id, right_id)))
    first = TreeHandler(lambda box: (("first",), TreeAux()), BOX_HANDLER.unflatten)
    second = TreeHandler(lambda box: (("second",), TreeAux()), BOX_HANDLER.unflatten)
    rules = root.get("$.tree.data.rules")
    remove_left = left.effect(
        lambda: rules.register(left.scope, TreeRules({Box: first}))
    )
    right.effect(lambda: rules.register(right.scope, TreeRules({Box: second})))
    assert rules.resolve(joined.scope).handlers[Box] is first
    remove_left()
    assert rules.resolve(joined.scope).handlers[Box] is second
    with pytest.raises(ValueError, match="already registered"):
        right.effect(lambda: rules.register(right.scope, TreeRules({Box: first})))
    assert rules.resolve(joined.scope).handlers[Box] is second
    override = right.derive()
    remove_override = override.effect(
        lambda: rules.register(override.scope, TreeRules({Box: first}))
    )
    assert rules.resolve(override.scope).handlers[Box] is first
    assert rules.resolve(joined.scope).handlers[Box] is second
    remove_override()
    assert rules.resolve(override.scope).handlers[Box] is second
    root.dispose()


def test_isolated_tree_rules_do_not_affect_declaration_or_parent_rules() -> None:
    root = Context()
    isolated = root.derive()
    root.get("$.tree.data.rules").bind(isolated.scope, ScopeBinding(blocked=True))
    isolated.declare({"group": {"value": leaf()}})
    isolated.set("group.value", 3)
    tree = ["group.value"]
    with pytest.raises(TypeError, match="leaf type list"):
        eval_tree(isolated, tree)
    assert root.get("$.tree.data.rules").resolve(root.scope).handlers[list]
    assert isolated.get("group.value") == 3
    root.dispose()


def test_tree_rules_snapshot_handlers_and_preserve_reconstruction() -> None:
    source = {Box: BOX_HANDLER}
    rules = TreeRules(source)
    source.clear()
    leaves, definition = tree_flatten(Box(1), rules=rules)
    assert leaves == [1]
    assert definition.unflatten([2]) == Box(2)
    with pytest.raises(TypeError):
        rules.handlers[Box] = BOX_HANDLER
    empty = TreeRules()
    box = Box(1)
    assert list(iter_leaves(box, rules=empty)) == [box]


def test_tree_configuration_namespaces_contain_only_rules() -> None:
    ctx = Context()
    assert ctx.get("$.tree").keys() == ("data",)
    view = ctx.get("$.tree.data")
    assert tuple(view.keys()) == ("rules",)
    assert view.get("rules") is ctx.get("$.tree.data.rules")
    with pytest.raises(ContextPathError):
        ctx.entry_def("$.tree.data.resolver")
    ctx.dispose()


def test_evaluation_snapshots_evaluators_before_container_callbacks() -> None:
    ctx = Context()
    evaluators = ctx.get("$.eval.handlers")
    remove = ctx.effect(
        lambda: evaluators.register(
            ctx.scope, {int: lambda ctx, values: [10] * len(values)}
        )
    )

    def flatten(box):
        remove()
        return (box.value,), TreeAux()

    ctx.effect(
        lambda: ctx.get("$.tree.data.rules").register(
            ctx.scope, TreeRules({Box: TreeHandler(flatten, BOX_HANDLER.unflatten)})
        )
    )
    assert eval_tree(ctx, Box(1)) == Box(10)
    with pytest.raises(TypeError, match="leaf type int"):
        eval_tree(ctx, Box(1))
    ctx.dispose()


async def test_inflight_evaluation_uses_captured_rules_until_reconstruction() -> None:
    ctx = Context()
    entered, finish = asyncio.Event(), asyncio.Event()

    async def evaluate(ctx, values):
        entered.set()
        await finish.wait()
        return [value + 1 for value in values]

    remove_rules = ctx.effect(
        lambda: ctx.get("$.tree.data.rules").register(
            ctx.scope, TreeRules({Box: BOX_HANDLER})
        )
    )
    remove_evaluator = ctx.effect(
        lambda: ctx.get("$.eval.handlers").register(ctx.scope, {int: evaluate})
    )
    pending = asyncio.create_task(await_result(eval_tree(ctx, Box(1))))
    await entered.wait()
    remove_rules()
    remove_evaluator()
    finish.set()
    assert await pending == Box(2)
    tree = Box(1)
    with pytest.raises(TypeError, match="leaf type Box"):
        eval_tree(ctx, tree)
    await await_result(ctx.dispose())


def test_node_assembly_stays_independent_of_the_execution_context() -> None:
    @node(inject_ctx=True)
    def consume(ctx, *, value):
        return value

    graph = consume.partial(value=auto(Box(3)))
    left, right = Context(), Context()
    left.effect(
        lambda: left.get("$.tree.data.rules").register(
            left.scope, TreeRules({Box: BOX_HANDLER})
        )
    )
    left.effect(
        lambda: left.get("$.eval.handlers").register(
            left.scope, {int: lambda ctx, values: [value * 2 for value in values]}
        )
    )
    assert graph(left) == Box(6)
    with pytest.raises(TypeError, match="leaf type Box"):
        graph(right)
    rules = left.get("$.inspection.tree_rules").resolve(left.scope)
    assert list(iter_leaves(graph, rules=rules)) == [
        graph.func,
        graph.get("value").value,
    ]
    left.dispose()
    right.dispose()


def test_node_result_uses_scoped_data_tree_rules() -> None:
    root = Context()
    root.declare({"group": {"value": leaf()}})
    plugin = root.fork()
    handler = TreeHandler(
        lambda box: ((box.value,), TreeAux(children_keys=(AttributeKey("value"),))),
        BOX_HANDLER.unflatten,
    )
    plugin.effect(
        lambda: root.get("$.tree.data.rules").register(
            plugin.scope, TreeRules({Box: handler})
        )
    )
    result = Box(7)
    assert node(lambda: result).to(Box("group.value"))(root) is result
    assert root.get("group.value") == 7
    plugin.dispose()
    assert Box not in root.get("$.tree.data.rules").resolve(root.scope).handlers
    assert root.get("group.value") == 7
    root.dispose()


def test_failed_default_application_releases_partial_root(monkeypatch) -> None:
    from slyme.context import core

    apply_defaults = core._install_defaults
    constructed = []

    def fail(ctx):
        constructed.append(ctx)
        apply_defaults(ctx)
        raise ValueError("applying defaults failed")

    monkeypatch.setattr(core, "_install_defaults", fail)
    with pytest.raises(ValueError, match="applying defaults failed"):
        Context()
    ctx = constructed[0]
    assert not ctx._store._entries
    assert not ctx._store._entries
    assert all(not usage.viewers for usage in ctx._store._scope_usages.values())
    assert not ctx._lifecycle._effects


@pytest.mark.parametrize(
    ("path", "wrap", "builtin"),
    [
        ("$.tree.data.rules", TreeRules, list),
        ("$.inspection.tree_rules", TreeRules, list),
        ("$.eval.handlers", dict, str),
    ],
)
def test_default_layers_reject_conflicting_batches_without_partial_registration(
    path, wrap, builtin
) -> None:
    ctx = Context()
    compose = ctx.get(path)
    handler = (lambda ctx, values: values) if path == "$.eval.handlers" else BOX_HANDLER
    initial = compose.resolve(ctx.scope)
    count = len(compose)

    # The new class precedes the conflict: rejection must not reserve either key.
    with pytest.raises(ValueError, match="already registered"):
        compose.register(ctx.scope, wrap({Box: handler, builtin: handler}))
    assert compose.resolve(ctx.scope) == initial
    assert len(compose) == count

    remove = ctx.effect(lambda: compose.register(ctx.scope, wrap({Box: handler})))
    with pytest.raises(ValueError, match="already registered"):
        compose.register(ctx.scope, wrap({Box: handler}))
    remove()
    remove()
    assert compose.resolve(ctx.scope) == initial

    ctx.effect(lambda: compose.register(ctx.scope, wrap({Box: handler})))
    ctx.dispose()
    assert not tuple(compose.layers())


@pytest.mark.parametrize(
    ("path", "wrap"),
    [
        ("$.tree.data.rules", TreeRules),
        ("$.inspection.tree_rules", TreeRules),
        ("$.eval.handlers", dict),
    ],
)
def test_shared_identity_rejects_duplicate_classes_but_child_layers_can_override(
    path, wrap
) -> None:
    root = Context()
    compose = root.get(path)
    identity = Identity()
    left = root.derive()
    compose.bind(left.scope, identity)
    right = root.derive()
    compose.bind(right.scope, identity)
    first = (lambda ctx, values: values) if path == "$.eval.handlers" else BOX_HANDLER
    second = (
        (lambda ctx, values: [])
        if path == "$.eval.handlers"
        else TreeHandler(lambda box: ((2,), TreeAux()), BOX_HANDLER.unflatten)
    )
    left.effect(lambda: compose.register(left.scope, wrap({Box: first})))
    with pytest.raises(ValueError, match="already registered"):
        right.effect(lambda: compose.register(right.scope, wrap({Box: second})))
    inherited = compose.resolve(right.scope)

    child = right.derive()
    remove = child.effect(lambda: compose.register(child.scope, wrap({Box: second})))
    effective = compose.resolve(child.scope)
    handlers = effective if path == "$.eval.handlers" else effective.handlers
    assert handlers[Box] is second
    remove()
    assert compose.resolve(child.scope) == inherited

    left.dispose()
    right.effect(lambda: compose.register(right.scope, wrap({Box: second})))
    root.dispose()
    assert not tuple(compose.layers())


def test_evaluator_layer_keeps_registration_keys_after_source_mapping_changes() -> None:
    ctx = Context()
    compose = ctx.get("$.eval.handlers")

    def handler(ctx, values):
        return values

    source = {Box: handler}
    remove = ctx.effect(lambda: compose.register(ctx.scope, source))
    snapshot = compose.resolve(ctx.scope)
    source.clear()
    remove()
    assert snapshot[Box] is handler
    assert Box not in compose.resolve(ctx.scope)
    ctx.effect(lambda: compose.register(ctx.scope, {Box: handler}))
    ctx.dispose()


def test_tree_layer_empty_registrations_can_be_disposed_independently() -> None:
    ctx = Context()
    compose = ctx.get("$.tree.data.rules")
    remove = ctx.effect(lambda: compose.register(ctx.scope, TreeRules()))
    other = ctx.effect(lambda: compose.register(ctx.scope, TreeRules()))
    assert compose.resolve(ctx.scope).handlers == DATA_RULES.handlers
    remove()
    assert compose.resolve(ctx.scope).handlers == DATA_RULES.handlers
    other()
    assert compose.resolve(ctx.scope).handlers == DATA_RULES.handlers
    ctx.dispose()


def test_shared_defaults_reject_provider_replacement_but_allow_layer_binding() -> None:
    with pytest.raises(ContextPathError, match="Shared path"):
        Context(
            bindings={"$.tree.data.rules": Identity()},
            facet_factory=lambda _: pytest.fail("Unexpected facet construction"),
        )
    root = Context(facet_factory=lambda ctx: ctx.get("$.tree.data.rules", local=True))
    try:
        assert root.facet is root.get("$.tree.data.rules")
        assert root.facet.resolve(root.scope).handlers
        child = root.derive()
        root.facet.bind(child.scope, ScopeBinding(blocked=True))
        defaults = root.get("$").flatten()
        assert set(defaults) == {
            "$.tree.data.rules",
            "$.eval.handlers",
            "$.inspection.tree_rules",
        }
        assert child.get("$", local=True).flatten(local=True) == defaults
        for key, provider in defaults.items():
            assert child.get(key) is provider
            assert child.binding(key) is root.binding(key) is not None
            with pytest.raises(ContextPathError, match="Shared path"):
                child.bind(key, None)
            with pytest.raises(ContextPathError, match="existing"):
                child.register(key, object())
        assert not root.facet.resolve(child.scope).handlers
        root.facet.bind(child.scope, None)
        assert root.facet.resolve(child.scope).handlers
    finally:
        root.dispose()

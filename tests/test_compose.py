from __future__ import annotations

import gc
import weakref
from types import MappingProxyType

import pytest

import slyme.context as context_module
from slyme.context import (
    Compose,
    ComposeLayer,
    ComposeLayerInit,
    ComposeRegistration,
    Context,
    Identity,
    Scope,
    ScopeBinding,
    ScopedCompose,
    ScopedLayerInit,
    ScopedRegistration,
    SharedCompose,
    leaf,
)
from tests.compose_helpers import ValueLayer, collect_values, first_value, merge_values

R = {"hooks": leaf(), "tools": leaf()}


def test_composition_exports_its_layer_protocol() -> None:
    assert context_module.Compose is Compose
    assert context_module.ComposeLayer is ComposeLayer
    assert context_module.ScopedCompose is ScopedCompose
    assert context_module.SharedCompose is SharedCompose
    assert not hasattr(context_module, "Value")


def test_registration_origin_and_factory_closure_across_shared_writers() -> None:
    shared = Identity()
    created = []

    class NamedLayer(dict):
        def __init__(self, owner, identity):
            super().__init__()
            self.owner = owner
            self.identity = identity

        def register(self, registration: ScopedRegistration, /, name: str):
            assert self.identity is registration.binding.identity
            if name != "search":
                raise ValueError(f"{registration.scope.label} cannot register {name}")
            self[registration] = name

            def remove():
                del self[registration]

            return remove

    def factory(init: ScopedLayerInit):
        layer = NamedLayer(tools, init.identity)
        created.append(layer)
        return layer

    tools = ScopedCompose(factory=factory, query=len)
    left = Scope(label="left")
    tools.bind(left, shared)
    right = Scope(label="right")
    tools.bind(right, (shared, Identity()))
    first = tools.register(left, "search")
    second = tools.register(left, "search")
    third = tools.register(right, "search")
    (layer,) = created
    assert layer.owner is tools
    a, b, c = layer
    assert isinstance(a, ScopedRegistration)
    assert a != b and a.scope is b.scope is left
    assert a.binding is b.binding
    assert c.scope is right and c.binding != a.binding
    with pytest.raises(ValueError, match="right cannot register fetch"):
        tools.register(right, "fetch")
    second()
    assert list(layer) == [a, c]
    first()
    third()
    assert not tuple(tools.layers())
    with pytest.raises(ValueError, match="left cannot register fetch"):
        tools.register(left, "fetch")
    assert len(created) == 2 and created[-1].identity is shared


def test_layer_lookup_and_routes_distinguish_empty_and_hidden_identities() -> None:
    tools = ScopedCompose(factory=ValueLayer, query=collect_values)
    shared, empty = Identity(), Identity(blocked=True)
    hidden = Scope()
    remove_hidden = tools.register(hidden, "hidden")
    hidden_id = tools.binding(hidden).identity
    source = Scope()
    tools.bind(source, shared)
    scope = hidden.fork()
    tools.bind(scope, (shared, empty))
    binding = tools.binding(scope)
    assert tuple(tools.identities(scope)) == (shared, empty)
    assert tuple(tools.identities(scope, local=True)) == (shared,)
    assert tools.layer(shared) is tools.layer(empty) is None
    assert not tuple(tools.layers(scope))
    assert tuple(tools.identities()) == (hidden_id,)
    with pytest.raises(ValueError, match="requires a Scope"):
        tools.identities(local=True)

    remove = tools.register(source, "visible")
    layers = tools.layers(scope)
    layer = next(layers)
    assert layer is tools.layer(shared)
    assert isinstance(layer.init, ScopedLayerInit)
    assert layer.init.identity is shared
    assert tuple(layers) == ()
    assert tuple(tools.layers(scope)) == (layer,)
    assert tuple(tools.identities()) == (hidden_id, shared)
    assert tuple(tools.layers()) == (tools.layer(hidden_id), layer)
    assert tools.layer(empty) is None

    remove()
    assert tools.binding(scope) is binding
    assert tools.layer(shared) is None
    assert tuple(tools.identities(scope)) == (shared, empty)
    remove_hidden()
    assert not tools
    assert not tuple(tools.identities())


def test_first_value_query_uses_scope_and_registration_precedence() -> None:
    root = Scope(label="root")
    agent = root.fork(label="agent")
    values = ScopedCompose(factory=ValueLayer, query=first_value)
    remove_root = values.register(root, "root")
    remove_agent = values.register(agent, "agent")
    remove_later = values.register(agent, "later")

    assert values.resolve(root) == "root"
    assert values.resolve(agent) == "agent"
    override_scope = agent.fork()
    remove_override = values.register(override_scope, "override")
    assert values.resolve(override_scope) == "override"
    remove_override()
    assert values.resolve(override_scope) == "agent"
    remove_agent()
    assert values.resolve(agent) == "later"
    remove_later()
    assert values.resolve(agent) == "root"
    remove_root()
    with pytest.raises(LookupError, match="no value"):
        values.resolve(agent)


def test_query_follows_explicit_identity_order_then_parent() -> None:
    root = Scope(label="root")
    left = root.fork(label="left")
    right = root.fork(label="right")
    values = ScopedCompose(factory=ValueLayer, query=collect_values)
    left_id, right_id = Identity(), Identity()
    values.bind(left, ScopeBinding((left_id,)))
    values.bind(right, ScopeBinding((right_id,)))
    child = root.fork()
    values.bind(child, ScopeBinding((Identity(), left_id, right_id)))
    values.register(root, "root")
    values.register(left, "left")
    values.register(right, "right")
    values.register(child, "child-first")
    values.register(child, "child-last")

    assert values.resolve(child) == (
        "child-first",
        "child-last",
        "left",
        "right",
        "root",
    )
    assert values.resolve(child, local=True) == ("child-first", "child-last")
    layers = tuple(values.layers(child))
    assert tuple(tuple(layer.values()) for layer in layers) == (
        ("child-first", "child-last"),
        ("left",),
        ("right",),
        ("root",),
    )
    assert tuple(values.layers(child, local=True)) == layers[:1]


def test_mapping_query_preserves_registrations_and_uses_first_visible_key() -> None:
    root = Scope(label="root")
    child = root.fork(label="child")
    values = ScopedCompose(factory=ValueLayer, query=merge_values)
    remove_root = values.register(root, {"shared": "root", "root": 1})
    remove_child = values.register(child, {"shared": "child", "child": 2})
    remove_later = values.register(child, {"shared": "later"})

    assert values.resolve(child) == {"shared": "child", "child": 2, "root": 1}
    remove_child()
    assert values.resolve(child)["shared"] == "later"
    remove_later()
    assert values.resolve(child) == {"shared": "root", "root": 1}
    remove_root()
    assert values.resolve(child) == {}


def test_scoped_query_selects_multiple_scopes() -> None:
    def total(compose, left, right, *, scale):
        return scale * sum(
            sum(collect_values(compose, scope, local=True)) for scope in (left, right)
        )

    root = Scope()
    child = root.fork()
    values = ScopedCompose(factory=ValueLayer, query=total)
    values.register(root, 2)
    values.register(child, 3)
    assert values.resolve(root, child, scale=10) == 50


def test_registration_preserves_payload_and_assigns_independent_ids() -> None:
    scope = Scope()
    values = ScopedCompose(factory=ValueLayer, query=collect_values)
    record = {"value": "same", "metadata": MappingProxyType({"plugin": "example"})}
    remove_first = values.register(scope, record)
    remove_second = values.register(scope, record)
    layer = next(values.layers(scope))
    first_id, second_id = layer
    assert first_id is not second_id
    assert layer[first_id] is layer[second_id] is record
    snapshot = values.resolve(scope)

    remove_second()
    remove_second()
    assert tuple(layer) == (first_id,)
    assert values.resolve(scope) == (record,)
    remove_first()
    assert len(values) == 0
    assert snapshot == (record, record)
    assert not layer
    assert not tuple(values.layers())


def test_bind_shares_identity_only_in_that_compose() -> None:
    identity = Identity()
    shared = ScopedCompose(factory=ValueLayer, query=collect_values)
    independent = ScopedCompose(factory=ValueLayer, query=collect_values)

    left = Scope(label="left").fork()
    shared.bind(left, ScopeBinding((identity,), blocked=True))
    right = Scope(label="right").fork()
    shared.bind(right, ScopeBinding((identity,), blocked=True))
    shared.register(left, "left")
    shared.register(right, "right")
    independent.register(left, "independent")

    assert shared.resolve(left) == ("left", "right")
    assert shared.resolve(right, local=True) == ("left", "right")
    assert independent.resolve(right) == ()
    assert tuple(shared.layers(left)) == tuple(shared.layers(right))
    assert tuple(shared.identities()) == (identity,)


def test_binding_children_does_not_change_parent_binding() -> None:
    parent = Scope()
    values = ScopedCompose(factory=ValueLayer, query=collect_values)
    values.register(parent, "parent")
    original = values.binding(parent)
    assert original is not None
    inherited = parent.fork()
    assert values.resolve(inherited) == ("parent",)
    assert values.binding(inherited) is None

    first = parent.fork()
    values.bind(first, ScopeBinding())
    second = parent.fork()
    values.bind(second, ScopeBinding())
    assert first is not second
    assert first.parent == second.parent == parent
    assert values.binding(parent) is original
    assert values.resolve(parent) == ("parent",)
    assert values.resolve(first) == values.resolve(second) == ("parent",)

    remove = values.register(first, "private")
    assert values.resolve(first) == ("private", "parent")
    assert values.resolve(second) == ("parent",)
    assert values.resolve(parent) == ("parent",)
    remove()
    assert values.resolve(first) == ("parent",)


def test_several_composes_can_bind_one_scope() -> None:
    parent = Scope(label="parent")
    tools, events, unconfigured = (
        ScopedCompose(factory=ValueLayer, query=collect_values),
        ScopedCompose(factory=ValueLayer, query=collect_values),
        ScopedCompose(factory=ValueLayer, query=collect_values),
    )
    tools.register(parent, "parent tool")
    events.register(parent, "parent event")
    unconfigured.register(parent, "inherited")
    identity = Identity()
    peer = Scope()
    events.bind(peer, ScopeBinding((identity,), blocked=True))
    events.register(peer, "shared event")
    scope = parent.fork(label="derived")
    tools.bind(scope, ScopeBinding(blocked=True))
    events.bind(scope, ScopeBinding((identity,), blocked=True))
    assert scope.label == "derived"
    assert scope.parent == parent
    assert tuple(scope.lineage()) == (scope, parent)
    assert tools.resolve(scope) == ()
    assert events.resolve(scope) == ("shared event",)
    assert unconfigured.resolve(scope) == ("inherited",)
    assert tools.binding(scope).identity is not identity
    remove = tools.register(scope, "private tool")
    assert tools.resolve(scope) == ("private tool",)
    assert tools.resolve(parent) == ("parent tool",)
    remove()
    assert tools.resolve(scope) == ()


def test_bind_accepts_identity_lists_and_preserves_unconfigured_scopes() -> None:
    root = Scope()
    values = ScopedCompose(factory=ValueLayer, query=collect_values)
    left_id, right_id = Identity(), Identity()
    left = root.fork()
    values.bind(left, left_id)
    right = root.fork()
    values.bind(right, right_id)
    values.register(left, "left")
    values.register(right, "right")
    config = ScopeBinding((Identity(), left_id, right_id))
    scope = root.fork()
    values.bind(scope, config)
    assert scope.parent is root
    assert values.binding(scope) is config
    assert values.resolve(scope) == ("left", "right")
    empty = Scope()
    assert empty.parent is None
    assert values.resolve(empty) == ()


def test_rebinding_does_not_move_or_revoke_existing_contributions() -> None:
    writer, reader = Scope(), Scope()
    values = ScopedCompose(factory=ValueLayer, query=collect_values)
    assert values.resolve(writer) == ()
    assert values.binding(writer) is None
    remove_old = values.register(writer, "old")
    old = values.binding(writer).identity
    new = Identity()
    values.bind(writer, new)
    remove_new = values.register(writer, "new")
    values.bind(reader, [old, new])
    assert values.resolve(reader) == ("old", "new")
    assert values.resolve(writer) == ("new",)
    remove_old()
    assert values.resolve(reader) == ("new",)
    values.bind(writer, None)
    assert values.binding(writer) is None
    assert values.resolve(writer) == ()
    remove_new()
    assert values.resolve(reader) == ()


def test_empty_binding_does_not_retain_an_unreferenced_scope() -> None:
    values = ScopedCompose(factory=ValueLayer, query=collect_values)
    scope = Scope().fork()
    values.bind(scope, ScopeBinding())
    scope_ref = weakref.ref(scope)

    del scope
    gc.collect()

    assert scope_ref() is None
    assert not values._scope_bindings


def test_lookup_visits_a_shared_identity_only_once() -> None:
    root = Scope(label="root")
    identity = Identity()
    values = ScopedCompose(factory=ValueLayer, query=collect_values)

    left = root.fork()
    values.bind(left, ScopeBinding((identity,), blocked=False))
    right = root.fork()
    values.bind(right, ScopeBinding((identity,), blocked=False))
    child = left.fork()
    values.bind(child, ScopeBinding((identity, identity)))
    values.register(left, "left")
    values.register(right, "right")
    values.register(root, "root")

    assert values.resolve(child) == ("left", "right", "root")


@pytest.mark.parametrize("label", [None, "", "shared"])
def test_sparse_reads_see_new_bindings_without_allocating_identities(
    label: str | None,
) -> None:
    identity = Identity(label)
    root = Scope()
    left = root.fork()
    right = root.fork()
    unbound = Scope(parent=left)
    child = unbound.fork()
    values = ScopedCompose(factory=ValueLayer, query=collect_values)

    assert values.resolve(child) == ()
    values.bind(left, ScopeBinding((identity,), blocked=False))
    values.bind(right, ScopeBinding((identity,), blocked=False))
    remove = values.register(left, "shared")
    assert values.resolve(child) == ("shared",)
    values.register(root, "root")
    identities_before = dict(values._scope_bindings)
    assert values.resolve(child) == ("shared", "root")
    assert values.resolve(child, local=True) == ()
    assert dict(values._scope_bindings) == identities_before

    remove()
    assert values.resolve(child) == ("root",)
    values.register(right, "new")
    assert values.resolve(child) == ("new", "root")


def test_compose_retains_scope_and_value_until_exact_disposal() -> None:
    class Value:
        pass

    values = ScopedCompose(factory=ValueLayer, query=collect_values)
    scope = Scope()
    value = Value()
    scope_ref = weakref.ref(scope)
    value_path = weakref.ref(value)
    dispose = values.register(scope, value)

    del scope
    del value
    gc.collect()

    assert scope_ref() is not None
    assert value_path() is not None
    assert len(values) == 1

    dispose()
    gc.collect()

    assert scope_ref() is None
    assert value_path() is None
    assert len(values) == 0
    dispose()


def test_compose_disposer_does_not_retain_an_already_removed_value() -> None:
    class Value:
        pass

    values = ScopedCompose(factory=ValueLayer, query=collect_values)
    scope = Scope()
    value = Value()
    value_path = weakref.ref(value)
    dispose = values.register(scope, value)

    dispose()
    del value
    gc.collect()

    assert value_path() is None
    dispose()


def test_layer_is_removed_after_the_last_shared_identity_entry_leaves() -> None:
    values = ScopedCompose(factory=ValueLayer, query=collect_values)
    identity = Identity()
    left = Scope().fork()
    values.bind(left, ScopeBinding((identity,), blocked=True))
    right = Scope().fork()
    values.bind(right, ScopeBinding((identity,), blocked=True))
    remove_left = values.register(left, "left")
    layer = values.layer(identity)
    remove_right = values.register(right, "right")
    assert values.layer(identity) is layer
    assert values.resolve(left) == ("left", "right")

    remove_left()
    assert values.layer(identity) is layer
    assert len(values) == 1
    remove_right()
    assert values.layer(identity) is None
    assert not layer
    assert not values

    remove_new = values.register(left, "new")
    assert values.layer(identity) is not layer
    remove_left()
    remove_right()
    assert values.resolve(right) == ("new",)
    remove_new()
    assert not values


def test_compose_disposer_owns_compose_until_release() -> None:
    values = ScopedCompose(factory=ValueLayer, query=collect_values)
    compose_ref = weakref.ref(values)
    remove = values.register(Scope(), "value")
    del values
    gc.collect()
    assert compose_ref() is not None
    remove()
    gc.collect()
    assert compose_ref() is None
    remove()


def test_layer_disposer_owns_cleanup_state_and_releases_it_after_disposal() -> None:
    calls = []

    class Value:
        pass

    class Layer:
        def register(self, registration, /, value):
            def dispose():
                assert value is value_path()
                assert scope_ref() is not None
                assert not values
                calls.append("disposed")

            return dispose

    values = ScopedCompose(factory=lambda _: Layer(), query=len)
    scope, value = Scope(), Value()
    scope_ref, value_path = weakref.ref(scope), weakref.ref(value)
    dispose = values.register(scope, value)
    layer_ref = weakref.ref(next(values.layers()))
    del scope, value
    gc.collect()
    assert scope_ref() is not None
    assert value_path() is not None

    dispose()
    dispose()
    gc.collect()
    assert len(calls) == 1
    assert scope_ref() is None
    assert value_path() is None
    assert layer_ref() is None


@pytest.mark.parametrize("keep_other_entry", [False, True])
def test_registration_reuses_only_an_active_layer(keep_other_entry: bool) -> None:
    values = ScopedCompose(factory=ValueLayer, query=collect_values)
    identity = Identity()
    scope = Scope()
    values.bind(scope, identity)
    remove = values.register(scope, "old")
    layer = values.layer(identity)
    if keep_other_entry:
        remove_other = values.register(scope, "other")
    remove()
    remove_new = values.register(scope, "new")
    if keep_other_entry:
        assert values.layer(identity) is layer
        assert values.resolve(scope) == ("other", "new")
        remove_other()
    else:
        assert not layer
        assert values.layer(identity) is not layer
    assert values.resolve(scope) == ("new",)
    remove_new()
    assert not values


def test_context_identity_cleanup_clears_value_and_preserves_new_tokens() -> None:
    root = Context()
    root.declare({"value": leaf(mode="register")})
    identity = Identity(blocked=True)
    child = root.derive(bindings={"value": ScopeBinding((identity,), blocked=False)})
    binding = root._store._entry("value")
    remove = root._store.register(child.scope, "value", "old")
    assert binding._scope_bindings[child.scope].identities[0].blocked

    child.dispose()
    assert not binding._data
    replacement = root.derive(
        bindings={"value": ScopeBinding((identity,), blocked=False)}
    )
    replacement.register("value", "new")
    remove()
    assert replacement.get("value") == "new"
    root.dispose()
    assert not binding._data


def test_all_values_are_explicit_and_scoped_reads_do_not_leak() -> None:
    left = Scope(label="left")
    right = Scope(label="right")
    values = ScopedCompose(factory=ValueLayer, query=collect_values)
    left_id, right_id = Identity(), Identity()
    values.bind(left, ScopeBinding((left_id,)))
    values.bind(right, ScopeBinding((right_id,)))
    combined = Scope()
    values.bind(combined, ScopeBinding((Identity(), left_id, right_id)))
    values.register(left, "left")
    values.register(right, "right")

    assert values.resolve(left) == ("left",)
    assert values.resolve(right) == ("right",)
    assert values.resolve(combined) == ("left", "right")
    assert {value for layer in values.layers() for value in layer.values()} == {
        "left",
        "right",
    }
    with pytest.raises(ValueError, match="requires a Scope"):
        tuple(values.layers(local=True))


def test_context_fork_shares_scope_unless_one_is_explicit() -> None:
    root = Context()
    root.declare(R)
    shared = root.fork()
    child_scope = root.scope.fork(label="child")
    isolated = root.fork(scope=child_scope)

    assert shared.scope is root.scope
    assert isolated.scope is child_scope
    assert isolated.parent is root


def test_context_data_and_scope_identity_are_orthogonal() -> None:
    path = "tools"
    root = Context()
    root.declare(R)
    left_id, right_id = Identity(), Identity()
    left = root.derive(bindings={path: left_id})
    right = root.derive(bindings={path: right_id})
    combined = root.derive(
        bindings={path: ScopeBinding((Identity(), left_id, right_id))}
    )
    left.set(path, "left")
    right.set(path, "right")
    assert left.get(path) == "left"
    assert right.get(path) == "right"
    assert combined.get(path) == "left"
    left.delete(path)
    assert combined.get(path) == "right"
    root.dispose()


def test_independent_context_roots_do_not_share_data_with_the_same_scope() -> None:
    path = "tools"
    scope = Scope(label="shared-identity")
    left = Context(scope=scope)
    left.declare(R)
    right = Context(scope=scope)
    right.declare(R)

    left.set(path, "left")

    assert left.get(path) == "left"
    assert not right.exists(path)


def test_context_can_shadow_a_compose_as_an_ordinary_leaf() -> None:
    tools_ref = "tools"
    root = Context()
    root.declare({"tools": leaf(mode="register")})
    inherited = ScopedCompose(factory=ValueLayer, query=collect_values)
    root.register(tools_ref, inherited)
    child = root.fork(scope=root.scope.fork(label="child"))

    inherited.register(root.scope, "root-tool")
    inherited.register(child.scope, "agent-tool")
    assert child.get(tools_ref) is inherited
    assert inherited.resolve(child.scope) == ("agent-tool", "root-tool")

    isolated = ScopedCompose(factory=ValueLayer, query=collect_values)
    child.register(tools_ref, isolated)
    isolated.register(child.scope, "isolated-tool")
    assert child.get(tools_ref) is isolated
    assert isolated.resolve(child.scope) == ("isolated-tool",)


def test_context_effect_owns_contributions_to_explicit_scopes() -> None:
    hooks_ref = "hooks"
    root = Context()
    root.declare({"hooks": leaf(mode="register")})
    hooks = ScopedCompose(factory=ValueLayer, query=collect_values)
    root.register(hooks_ref, hooks)
    child = root.fork(scope=root.scope.fork(label="child"))
    external = Scope(label="external")

    remove_bound = child.effect(
        lambda: child.get(hooks_ref).register(
            child.scope,
            "bound",
        )
    )
    child.effect(lambda: child.get(hooks_ref).register(external, "external"))

    assert hooks.resolve(child.scope) == ("bound",)
    assert hooks.resolve(external) == ("external",)

    remove_bound()
    remove_bound()
    assert hooks.resolve(child.scope) == ()
    child.dispose()
    assert hooks.resolve(external) == ()
    root.dispose()


def test_copying_composes_shares_instances_but_not_registration_ownership() -> None:
    source = Context()
    source.declare(R)
    hooks = ScopedCompose(factory=ValueLayer, query=collect_values)
    tools = SharedCompose(factory=ValueLayer, query=len)
    source.set("hooks", hooks)
    source.set("tools", tools)
    source.effect(lambda: hooks.register(source.scope, "handler"))
    source.effect(lambda: tools.register("search"))

    snapshot = Context()
    snapshot.declare(R)
    values = source.flatten()
    for path in R:
        snapshot.set(path, values[path])

    assert snapshot.get("hooks") is hooks
    assert hooks.resolve(source.scope) == ("handler",)
    assert hooks.resolve(snapshot.scope) == ()
    assert snapshot.get("tools") is tools
    assert tools.resolve() == 1

    source.dispose()
    assert hooks.resolve(source.scope) == ()
    assert snapshot.get("tools").resolve() == 0
    snapshot.dispose()


@pytest.mark.parametrize("compose", [ScopedCompose, SharedCompose])
def test_constructor_requires_query(compose) -> None:
    with pytest.raises(TypeError, match="query"):
        compose(factory=ValueLayer)


class CheckedLayer(ValueLayer):
    def register(self, registration, /, value):
        if value == "conflict":
            raise ValueError("conflicting registration")
        return super().register(registration, value)


def test_shared_compose_has_one_lazy_layer_and_unique_tokens() -> None:
    def collect(compose, *, local):
        assert compose is values
        layer = compose.layer
        return (local,) if layer is None else (local, *layer.values())

    values = SharedCompose(factory=CheckedLayer, query=collect)
    assert values.layer is None and not values
    assert values.resolve(local="empty") == ("empty",)
    with pytest.raises(ValueError, match="conflict"):
        values.register("conflict")
    assert values.layer is None and len(values) == 0
    first = values.register("same")
    layer = values.layer
    assert isinstance(layer.init, ComposeLayerInit)
    assert not isinstance(layer.init, ScopedLayerInit)
    second = values.register(value="same")
    with pytest.raises(ValueError, match="conflict"):
        values.register("conflict")
    assert values.layer is layer
    assert len(values) == 2
    a, b = layer
    assert isinstance(a, ComposeRegistration) and isinstance(b, ComposeRegistration)
    assert not isinstance(a, ScopedRegistration)
    assert a != b
    assert values.resolve(local="prefix") == ("prefix", "same", "same")
    first()
    first()
    assert list(layer) == [b]
    assert len(values) == 1
    assert values.resolve(local="after") == ("after", "same")
    second()
    assert not layer
    assert not values and values.layer is None
    layer_ref = weakref.ref(layer)
    del layer
    gc.collect()
    assert layer_ref() is None
    remove = values.register("replacement")
    assert values.resolve(local="after") == ("after", "replacement")
    remove()


def test_shared_query_receives_query_as_a_business_argument() -> None:
    def search(compose, *, query):
        return compose.layer, query

    def unused(init: ComposeLayerInit):
        pytest.fail("A query must not allocate a layer.")

    values = SharedCompose(factory=unused, query=search)
    assert values.resolve(query="name") == (None, "name")


def test_visible_containers_are_live_but_collect_is_a_snapshot() -> None:
    scope = Scope()
    values = ScopedCompose(factory=ValueLayer, query=collect_values)
    remove_first = values.register(scope, "first")
    layer = next(values.layers(scope))
    snapshot = values.resolve(scope)
    remove_second = values.register(scope, "second")
    assert next(values.layers(scope)) is layer
    assert tuple(layer.values()) == ("first", "second")
    assert snapshot == ("first",)
    remove_first()
    remove_second()
    assert not layer
    assert not tuple(values.layers())


def test_query_can_stop_before_reading_parent_bindings() -> None:
    parent = Scope()
    child = parent.fork()
    values = ScopedCompose(factory=ValueLayer, query=first_value)
    values.register(parent, "parent")
    values.register(child, "child")

    class Bindings(weakref.WeakKeyDictionary):
        def get(self, scope, default=None):
            if scope is parent:
                pytest.fail("A short-circuit query must not visit later Scopes.")
            return super().get(scope, default)

    values._scope_bindings = Bindings(values._scope_bindings)
    assert values.resolve(child) == "child"


def test_factory_is_lazy_and_registration_failure_does_not_leave_a_bucket() -> None:
    created = []

    def factory(init):
        data = CheckedLayer(init)
        created.append(data)
        return data

    values = ScopedCompose(factory=factory, query=len)
    scope = Scope()
    assert tuple(values.layers(scope)) == ()
    assert created == []
    with pytest.raises(ValueError, match="conflicting"):
        values.register(scope, "conflict")
    assert len(created) == 1
    assert not values
    remove = values.register(scope, "accepted")
    with pytest.raises(ValueError, match="conflicting"):
        values.register(scope, "conflict")
    assert len(created) == 2
    assert tuple(next(values.layers(scope)).values()) == ("accepted",)
    assert len(values) == 1
    remove()
    assert not values


def test_factory_failure_does_not_publish_data() -> None:
    def factory(_):
        raise ValueError("factory failed")

    values = ScopedCompose(factory=factory, query=len)
    with pytest.raises(ValueError, match="factory failed"):
        values.register(Scope(), 1)
    assert not values
    assert len(values) == 0


def test_custom_container_can_aggregate_zero_while_registrations_remain_live() -> None:
    class Total:
        def __init__(self):
            self.amount = 0
            self.contributions = {}

        def __bool__(self):
            pytest.fail("Container truthiness must not decide its lifetime.")

        def register(self, registration, /, amount):
            self.contributions[registration] = amount
            self.amount += amount

            def dispose():
                self.amount -= self.contributions.pop(registration)

            return dispose

    values = ScopedCompose(
        factory=lambda _: Total(),
        query=lambda compose, scope: sum(
            layer.amount for layer in compose.layers(scope)
        ),
    )
    scope = Scope()
    remove_positive = values.register(scope, 3)
    remove_negative = values.register(scope, -3)
    layer = next(values.layers(scope))
    assert values.resolve(scope) == 0
    assert len(values) == 2
    remove_positive()
    assert values.resolve(scope) == -3
    assert next(values.layers(scope)) is layer
    remove_negative()
    assert not values
    assert len(values) == 0


def test_custom_storage_controls_order_and_deletes_exact_duplicates() -> None:
    class OrderedLayer(list):
        def register(self, registration, /, value, *, position="append"):
            if position == "prepend":
                self.insert(0, (registration, value))
            else:
                self.append((registration, value))

            def dispose():
                self[:] = [entry for entry in self if entry[0] is not registration]

            return dispose

    values = ScopedCompose(
        factory=lambda _: OrderedLayer(),
        query=lambda compose, scope: tuple(
            value for layer in compose.layers(scope) for _, value in layer
        ),
    )
    scope = Scope()
    remove_first = values.register(scope, "same")
    remove_middle = values.register(scope, "middle", position="prepend")
    remove_last = values.register(scope, value="same", position="prepend")
    assert values.resolve(scope) == ("same", "middle", "same")
    remove_last()
    remove_last()
    assert values.resolve(scope) == ("middle", "same")
    remove_first()
    assert values.resolve(scope) == ("middle",)
    remove_middle()
    assert len(values) == 0


@pytest.mark.parametrize("shared", [False, True])
def test_cleanup_failure_is_replayed_without_touching_a_replacement(
    shared: bool,
) -> None:
    calls = []
    error = ValueError("custom cleanup failed")

    class FailingLayer(ValueLayer):
        def register(self, registration, /, value):
            self[registration] = value

            def dispose():
                assert not values
                calls.append(self.pop(registration))
                raise error

            return dispose

    if shared:
        values = SharedCompose(factory=FailingLayer, query=len)
        origin = ()
    else:
        values = ScopedCompose(factory=FailingLayer, query=len)
        origin = (Scope(),)

    dispose = values.register(*origin, "old")
    with pytest.raises(ValueError) as first:
        dispose()
    assert first.value is error
    assert not values
    values.register(*origin, "new")
    with pytest.raises(ValueError) as repeated:
        dispose()
    assert repeated.value is error
    assert calls == ["old"]
    layer = values.layer if shared else next(values.layers())
    assert tuple(layer.values()) == ("new",)


def test_custom_keyed_storage_looks_up_one_name_and_restores_hidden_contributions() -> (
    None
):
    class NamedLayer:
        def __init__(self):
            self.by_name = {}

        def register(self, registration, /, name, value):
            self.by_name.setdefault(name, {})[registration] = value

            def dispose():
                entries = self.by_name[name]
                del entries[registration]
                if not entries:
                    del self.by_name[name]

            return dispose

    def find(compose, scope, name):
        for layer in compose.layers(scope):
            entries = layer.by_name.get(name)
            if entries:
                return next(iter(entries.values()))
        raise LookupError(name)

    tools = ScopedCompose(
        factory=lambda _: NamedLayer(),
        query=find,
    )
    root = Scope()
    child = root.fork()
    remove_root = tools.register(root, "search", "root")
    remove_other = tools.register(root, "unrelated", "other")
    remove_child = tools.register(child, name="search", value="child")
    remove_later = tools.register(child, "search", value="later")
    assert tools.resolve(child, "search") == "child"
    remove_child()
    assert tools.resolve(child, "search") == "later"
    remove_later()
    assert tools.resolve(child, "search") == "root"
    remove_root()
    with pytest.raises(LookupError, match="search"):
        tools.resolve(child, "search")
    assert len(tools) == 1
    remove_other()
    assert not tuple(tools.layers())


def test_layer_can_register_without_a_value_and_accept_framework_names_as_options() -> (
    None
):
    class Flags:
        def __init__(self, enabled):
            self.enabled = enabled
            self.options = {}

        def register(self, registration, /, **options):
            self.options[registration] = options

            def dispose():
                del self.options[registration]

            return dispose

    values = ScopedCompose(factory=lambda _: Flags(enabled=True), query=len)
    scope = Scope()
    remove_empty = values.register(scope)
    remove_options = values.register(
        scope, scope="business scope", registration="business registration"
    )
    layer = next(values.layers(scope))
    assert layer.enabled
    assert list(layer.options.values()) == [
        {},
        {"scope": "business scope", "registration": "business registration"},
    ]
    remove_empty()
    assert len(layer.options) == 1
    remove_options()
    assert not tuple(values.layers())

from __future__ import annotations

from typing import Literal

import pytest

from slyme.context import Context, Identity, Scope, ScopeBinding, ScopedCompose, leaf
from slyme.context.store import ContextPathError
from tests.compose_helpers import ValueLayer, collect_values


@pytest.mark.parametrize("mode", ["scope", "identity"])
def test_binding_configuration_survives_all_viewer_lifetimes(
    mode: Literal["scope", "identity"],
) -> None:
    shared_identity = Identity("shared", blocked=mode == "identity")
    root = Context()
    root.declare({"value": leaf()})
    root.set("value", "parent")
    owner = root.derive(
        bindings={"value": ScopeBinding((shared_identity,), blocked=mode == "scope")}
    )
    scope = owner.scope
    viewer = root.fork(scope=scope)
    peer = root.derive(
        bindings={"value": ScopeBinding((shared_identity,), blocked=False)}
    )
    binding = root._store._entry("value")

    owner.dispose()
    assert not viewer.exists("value")
    assert binding._data[shared_identity].scopes == {scope, peer.scope}
    viewer.dispose()
    assert binding._scope_bindings[scope].blocked == (mode == "scope")
    assert binding._data[shared_identity].scopes == {peer.scope}

    restored = root.fork(scope=scope)
    expected = "parent" if mode == "scope" else None
    assert not restored.exists("value")
    assert peer.get("value", None) == expected
    assert binding._scope_bindings[scope].identities[0] is shared_identity
    restored.dispose()
    peer.dispose()
    assert shared_identity not in binding._data

    reused = root.fork(scope=scope)
    assert not reused.exists("value")
    assert binding._scope_bindings[scope].identities[0] is shared_identity
    fresh = root.fork(scope=root.scope.fork())
    assert fresh.get("value") == "parent"
    root.dispose()


def test_both_barriers_can_coexist_without_resetting_each_other() -> None:
    shared_identity = Identity("shared", blocked=True)
    root = Context()
    root.declare({"value": leaf()})
    root.set("value", "parent")
    left = root.derive(
        bindings={"value": ScopeBinding((shared_identity,), blocked=True)}
    )
    right = root.derive(
        bindings={"value": ScopeBinding((shared_identity,), blocked=True)}
    )
    binding = root._store._entry("value")
    assert binding._scope_bindings[left.scope].blocked
    assert binding._scope_bindings[left.scope].identities[0].blocked
    right.set("value", "local")
    assert left.get("value") == "local"
    left.delete("value")
    left.dispose()
    assert not right.exists("value")
    assert shared_identity.blocked
    root.dispose()


@pytest.mark.parametrize("mode", ["assign", "register"])
def test_derive_combines_per_field_identities_and_local_barriers(
    mode: Literal["assign", "register"],
) -> None:
    shared_identity = Identity("shared")
    root = Context()
    root.declare(
        {
            "first": leaf(mode=mode),
            "second": leaf(mode=mode),
            "other": leaf(),
        }
    )
    write_root = root.set if mode == "assign" else root.register
    write_root("first", "root first")
    write_root("second", "root second")
    root.set("other", "inherited")
    second = "second"
    left = root.derive(
        bindings={
            "first": ScopeBinding(blocked=True),
            second: ScopeBinding((shared_identity,), blocked=True),
        }
    )
    right = root.derive(
        bindings={
            "first": ScopeBinding(blocked=True),
            second: ScopeBinding((shared_identity,), blocked=True),
        }
    )
    observer = root.derive(
        bindings={second: ScopeBinding((shared_identity,), blocked=False)}
    )

    assert left.parent is root
    assert left.scope.parent == root.scope
    assert left.scope is not right.scope
    assert left.get("$.tree.data.rules") is root.get("$.tree.data.rules")
    assert left.get("other") == "inherited"
    assert not left.exists("first")
    assert not left.exists(second)
    assert observer.get(second) == "root second"

    write_left = left.set if mode == "assign" else left.register
    write_left("first", "private")
    write_left(second, "shared value")
    assert not right.exists("first")
    assert right.get(second) == observer.get(second) == "shared value"
    left.dispose()
    if mode == "assign":
        assert right.get(second) == "shared value"
        right.delete(second)
    else:
        assert not right.exists(second)
    assert not right.exists(second)
    assert observer.get(second) == "root second"
    assert root.get(second) == "root second"
    root.dispose()
    with pytest.raises(RuntimeError, match="disposed"):
        right.get("other")


def test_derive_allocates_distinct_identities_for_separate_bindings() -> None:
    root = Context()
    root.declare({"first": leaf(), "second": leaf()})
    child = root.derive(
        bindings={
            "first": ScopeBinding(blocked=True),
            "second": ScopeBinding(blocked=True),
        }
    )
    identities = [
        root._store._entry(path)._scope_bindings[child.scope].identities[0]
        for path in ("first", "second")
    ]
    assert identities[0] is not identities[1]
    nested = child.derive(bindings={"first": ScopeBinding(blocked=True)})
    child.set("first", "outer")
    child.set("second", "inherited")
    assert not nested.exists("first")
    assert nested.get("second") == "inherited"
    root.dispose()


@pytest.mark.parametrize("path", ["missing", "group", ""])
def test_derive_validates_all_paths_and_disposes_failed_child(path: str) -> None:
    root = Context()
    root.declare({"group": {"value": leaf()}})
    children = tuple(root._lifecycle._effects)
    bindings = dict(root._store._entries)
    with pytest.raises(ContextPathError):
        root.derive(
            bindings={
                "group.value": ScopeBinding(blocked=True),
                path: ScopeBinding(blocked=True),
            },
        )
    assert tuple(root._lifecycle._effects) == children
    assert root._store._entries == bindings
    root.dispose()


def test_last_spelling_of_a_path_wins_without_retaining_earlier_identities() -> None:
    shared_identity = Identity("shared")
    root = Context()
    root.declare({"value": leaf()})
    peer = root.derive(
        bindings={"value": ScopeBinding((shared_identity,), blocked=False)},
    )
    peer.set("value", "retained")
    binding = root._store._entry("value")
    last = ScopeBinding()
    child = root.derive(bindings={"value": last})
    assert child.binding("value") is last
    assert binding._data[shared_identity].scopes == {peer.scope}
    assert not shared_identity.blocked
    assert peer.get("value") == "retained"
    root.dispose()


def test_derive_with_empty_bindings_creates_a_scope_and_lifetime() -> None:
    root = Context()
    root.declare({"value": leaf()})
    root.set("value", "parent")
    child = root.derive(bindings={})
    assert child.parent is root
    assert child.scope.parent == root.scope
    assert child.get("value") == "parent"
    child.set("value", "child")
    assert root.get("value") == "parent"
    root.dispose()


@pytest.mark.parametrize("mode", ["scope", "identity"])
def test_declaration_withdrawal_removes_bindings_but_not_identity_configuration(
    mode: Literal["scope", "identity"],
) -> None:
    root = Context()
    withdraw = root.declare({"value": leaf()})
    identity = Identity(blocked=mode == "identity")
    child = root.derive(bindings={"value": ScopeBinding((identity,), blocked=True)})
    binding = root._store._entry("value")
    withdraw()
    assert not binding._data
    assert not binding._scope_bindings
    root.declare({"value": leaf()})
    root.set("value", "parent")
    assert child.get("value") == "parent"
    configured = child.derive(
        bindings={"value": ScopeBinding((identity,), blocked=False)}
    )
    assert configured.get("value", None) == (None if mode == "identity" else "parent")
    root.dispose()


def test_fork_distinguishes_shared_supplied_and_new_scopes() -> None:
    root = Context()
    shared = root.fork()
    explicit_none = root.fork(scope=None)
    configured = root.derive(bindings={})
    supplied = root.fork(scope=configured.scope)
    assert shared.scope is explicit_none.scope is root.scope
    assert configured.scope.parent == root.scope
    assert supplied.scope is configured.scope
    assert all(
        child.parent is root for child in (shared, explicit_none, configured, supplied)
    )
    root.dispose()


@pytest.mark.parametrize("method", ["fork", "derive"])
def test_context_children_do_not_propagate_the_parents_subclass(method) -> None:
    class ApplicationContext(Context):
        def __init__(self, application):
            super().__init__(facet_factory=lambda ctx: application)

    root = ApplicationContext("application")
    child = getattr(root, method)()
    configured = getattr(root, method)(facet_factory=lambda ctx: ctx.parent.facet)
    assert type(child) is type(configured) is Context
    assert child.parent is configured.parent is root
    assert child.root is configured.root is root
    assert child.facet is None
    assert configured.facet == "application"
    root.dispose()
    assert not root.children


def test_fork_selects_visibility_parents_independently_of_lifecycle() -> None:
    root = Context()
    root.declare({"value": leaf(), "other": leaf()})
    owner = root.fork(scope=root.scope.fork())
    owner.set("other", "owner")
    provider = root.fork(scope=root.scope.fork())
    provider.set("other", "provider")
    original = provider.scope.parent
    identity = Identity()
    child = owner.fork(
        scope=provider.scope.fork(label="derived"),
        bindings={"value": ScopeBinding((identity,), blocked=True)},
    )
    assert child.parent is owner
    assert child.root is root
    assert child.scope is not provider.scope
    assert child.scope.parent == provider.scope
    assert child.scope.label == "derived"
    assert child.get("other") == "provider"
    assert provider.scope.parent == original
    child.set("value", "owned")
    binding = root._store._entry("value")
    assert binding._data[identity].scopes == {child.scope}
    owner.dispose()
    assert identity not in binding._data
    with pytest.raises(RuntimeError, match="disposed"):
        child.get("value")
    assert provider.get("other") == "provider"
    root.dispose()


@pytest.mark.parametrize("options", [{}, {"bindings": None}, {"bindings": {}}])
def test_derive_without_bindings_creates_an_owned_inheriting_scope(options) -> None:
    root = Context()
    root.declare({"value": leaf()})
    root.set("value", "parent")
    child = root.derive(**options)
    explicit = root.fork(scope=root.scope.fork())
    assert child.parent is root
    assert child.root is root
    assert child.scope is not root.scope
    assert child.scope.parent == root.scope
    assert tuple(child.scope.lineage()) == (child.scope, root.scope)
    assert child.get("value") == explicit.get("value") == "parent"
    assert not child.exists("value", local=True)
    assert child.get("$.tree.data.rules") is root.get("$.tree.data.rules")

    child.set("value", "child")
    assert root.get("value") == explicit.get("value") == "parent"
    child.delete("value")
    root.set("value", "updated")
    assert child.get("value") == explicit.get("value") == "updated"
    released = []
    child.effect(lambda: lambda: released.append("child"))
    root.dispose()
    assert released == ["child"]
    with pytest.raises(RuntimeError, match="disposed"):
        child.get("value")


@pytest.mark.parametrize("constructor", [True, False])
def test_child_rejects_scopes_outside_the_root_before_setup(constructor) -> None:
    ancestor = Scope()
    root = Context(scope=ancestor.fork(label="root"))
    parent = root.derive()
    root.declare({"value": leaf()})
    effects = tuple(parent._lifecycle._effects)
    viewers = {
        scope: usage.viewers.copy()
        for scope, usage in root._store._scope_usages.items()
    }
    create = (
        (lambda **kwargs: Context(parent=parent, **kwargs))
        if constructor
        else parent.fork
    )
    for scope in (Scope(), ancestor, ancestor.fork(label="root")):
        with pytest.raises(ValueError, match="root Context's Scope"):
            create(
                scope=scope,
                bindings={"value": Identity()},
                facet_factory=lambda _: pytest.fail("Invalid Scope reached the facet"),
            )
        assert not parent.children
        assert tuple(parent._lifecycle._effects) == effects
        assert {
            s: usage.viewers for s, usage in root._store._scope_usages.items()
        } == viewers
        assert root.binding("value", scope) is None
    assert parent.fork(scope=root.scope).scope is root.scope
    root.dispose()


def test_fork_selects_fields_and_allows_a_sibling_scope() -> None:
    root = Context()
    root.declare({"first": leaf(), "second": leaf()})
    left_id, right_id = Identity(), Identity()
    left = root.derive(bindings={"first": left_id})
    right = root.derive(bindings={"first": right_id, "second": right_id})
    left.set("first", "left")
    right.set("first", "right")
    right.set("second", "right")
    child = root.derive(
        bindings={
            "first": ScopeBinding((Identity(), left_id, right_id)),
            "second": ScopeBinding((Identity(), right_id)),
        },
    )
    assert child.scope.parent is root.scope
    assert child.get("first") == "left"
    assert child.get("second") == "right"
    independent = child.fork(scope=root.scope.fork(label="independent"))
    assert independent.parent is child
    assert independent.scope.parent is root.scope
    assert independent.scope.label == "independent"
    assert independent.get("second", None) is None
    assert independent.get("$.tree.data.rules") is root.get("$.tree.data.rules")
    independent.set("first", "private")
    assert independent.get("first") == "private"
    root.dispose()


def test_path_and_compose_bindings_share_scope_without_replacing_providers() -> None:
    root = Context()
    root.declare({"service": leaf(), "tools": leaf()})
    root.set("service", "parent service")
    tools, hooks = (
        ScopedCompose(factory=ValueLayer, query=collect_values),
        ScopedCompose(factory=ValueLayer, query=collect_values),
    )
    root.set("tools", tools)
    root.effect(lambda: tools.register(root.scope, "parent tool"))
    root.effect(lambda: hooks.register(root.scope, "parent hook"))
    shared = Identity("tools")
    config = ScopeBinding((shared,), blocked=False)
    child = root.derive(bindings={"service": ScopeBinding(blocked=True)})
    tools.bind(child.scope, config)
    hooks.bind(child.scope, ScopeBinding(blocked=True))
    assert tuple(child.scope.lineage()) == (child.scope, root.scope)
    assert child.get("tools") is tools
    assert not child.exists("service")
    assert tools.resolve(child.scope) == ("parent tool",)
    assert hooks.resolve(child.scope) == ()
    assert tools._scope_bindings[child.scope] is config
    assert (
        tools._scope_bindings[child.scope].identities[0]
        is not hooks._scope_bindings[child.scope].identities[0]
    )
    child.effect(lambda: tools.register(child.scope, "child tool"))
    child.effect(lambda: hooks.register(child.scope, "child hook"))
    assert tools.resolve(child.scope) == ("child tool", "parent tool")
    assert tools.resolve(root.scope) == ("parent tool",)
    assert hooks.resolve(child.scope) == ("child hook",)
    child.dispose()
    assert tools.resolve(root.scope) == ("parent tool",)
    assert hooks.resolve(root.scope) == ("parent hook",)
    root.dispose()


def test_path_and_compose_object_targets_configure_different_storage() -> None:
    root = Context()
    root.declare({"tools": leaf()})
    original = ScopedCompose(factory=ValueLayer, query=collect_values)
    root.set("tools", original)
    root.effect(lambda: original.register(root.scope, "parent"))
    child = root.derive(bindings={"tools": ScopeBinding(blocked=True)})
    original.bind(child.scope, ScopeBinding(blocked=True))
    assert not child.exists("tools")
    assert original.resolve(child.scope) == ()
    replacement = ScopedCompose(factory=ValueLayer, query=collect_values)
    child.set("tools", replacement)
    child.effect(lambda: replacement.register(child.scope, "replacement"))
    assert child.get("tools").resolve(child.scope) == ("replacement",)
    assert original.resolve(child.scope) == ()
    assert root.get("tools") is original
    root.dispose()


@pytest.mark.parametrize(
    ("invalid", "error", "message"),
    [
        ({"missing": Identity()}, ContextPathError, "missing"),
        ({"second": iter(())}, ValueError, "writable Identity"),
    ],
)
def test_fork_preflights_bindings_on_a_shared_scope(invalid, error, message) -> None:
    root = Context()
    root.declare({"first": leaf(), "second": leaf()})
    root.set("first", 1)
    before = root.binding("first")
    effects = tuple(root._lifecycle._effects)
    with pytest.raises(error, match=message):
        root.fork(
            bindings={"first": Identity(), **invalid},
            facet_factory=lambda child: pytest.fail("Bindings must succeed first"),
        )
    assert tuple(root._lifecycle._effects) == effects
    assert not root.children
    assert root.binding("first") is before
    assert root.get("first") == 1
    assert root.binding("second") is None
    root.dispose()


def test_explicit_identity_binding_accepts_scope_binding() -> None:
    root = Context()
    root.declare({"value": leaf()})
    identity = Identity()
    child = root.derive(bindings={"value": ScopeBinding((identity,))})
    child.set("value", "child")
    assert child.get("value") == "child"
    root.dispose()


@pytest.mark.parametrize("level", ["none", "scope", "identity"])
def test_context_and_compose_bindings_keep_the_explicit_binding(
    level: str,
) -> None:
    root = Context()
    root.declare({"value": leaf()})
    root.set("value", "parent")
    values = ScopedCompose(factory=ValueLayer, query=collect_values)
    root.effect(lambda: values.register(root.scope, "parent"))
    config = (
        ScopeBinding(blocked=True)
        if level == "scope"
        else ScopeBinding((Identity(blocked=True),))
        if level == "identity"
        else ScopeBinding()
    )
    child = root.derive(bindings={"value": config})
    values.bind(child.scope, config)
    independent = root.scope.fork()
    values.bind(independent, config)
    bindings = (
        root._store._entry("value")._scope_bindings[child.scope],
        values._scope_bindings[child.scope],
        values._scope_bindings[independent],
    )
    assert all(binding is config for binding in bindings)
    assert child.get("value", None) == ("parent" if level == "none" else None)
    assert values.resolve(independent) == (("parent",) if level == "none" else ())
    assert independent.parent == root.scope
    root.dispose()


@pytest.mark.parametrize("blocked", [False, True])
def test_identity_shorthand_keeps_its_policy_without_a_scope_barrier(
    blocked: bool,
) -> None:
    root = Context()
    root.declare({"value": leaf()})
    root.set("value", "parent")
    values = ScopedCompose(factory=ValueLayer, query=collect_values)
    root.effect(lambda: values.register(root.scope, "parent"))
    identity = Identity(blocked=blocked)
    child = root.derive(bindings={"value": identity})
    values.bind(child.scope, identity)
    peer = root.derive(bindings={"value": ScopeBinding((identity,))})
    independent = root.scope.fork()
    values.bind(independent, identity)
    bindings = (
        root._store._entry("value")._scope_bindings[child.scope],
        values._scope_bindings[child.scope],
        values._scope_bindings[independent],
    )
    assert all(
        binding.identities[0] is identity and not binding.blocked
        for binding in bindings
    )
    assert child.get("value", None) == (None if blocked else "parent")
    assert values.resolve(independent) == (() if blocked else ("parent",))
    child.set("value", "shared")
    assert peer.get("value") == "shared"
    remove = child.effect(lambda: values.register(child.scope, "shared"))
    expected = ("shared",) if blocked else ("shared", "parent")
    assert values.resolve(independent) == expected
    child.delete("value")
    remove()
    assert peer.get("value", None) == (None if blocked else "parent")
    root.dispose()


@pytest.mark.parametrize("mode", ["assign", "register"])
def test_default_binding_falls_back_after_local_value_removal(
    mode: Literal["assign", "register"],
) -> None:
    root = Context()
    root.declare({"value": leaf(mode=mode)})
    write = root.set if mode == "assign" else root.register
    write("value", "parent")
    child = root.derive(bindings={"value": ScopeBinding()})
    sibling = root.derive(bindings={"value": ScopeBinding()})
    assert child.get("value") == "parent"
    assert not child.exists("value", local=True)
    if mode == "assign":
        child.set("value", "child")
        assert child.get("value") == "child"
        child.delete("value")
    else:
        remove = child.register("value", "child")
        assert child.get("value") == "child"
        remove()
    assert child.get("value") == sibling.get("value") == "parent"
    write_child = child.set if mode == "assign" else child.register
    write_child("value", "child")
    assert sibling.get("value") == root.get("value") == "parent"
    root.dispose()


def test_compose_bind_does_not_register_a_context_or_own_contributions() -> None:
    root = Context()
    values = ScopedCompose(factory=ValueLayer, query=collect_values)
    children = tuple(root._lifecycle._effects)
    scope = root.scope.fork()
    values.bind(scope, ScopeBinding())
    assert tuple(root._lifecycle._effects) == children
    assert scope not in root._store._scope_usages
    remove = values.register(scope, "independent")
    root.dispose()
    assert values.resolve(scope) == ("independent",)
    remove()
    assert values.resolve(scope) == ()

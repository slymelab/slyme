from __future__ import annotations

import gc
import weakref

import pytest

from slyme.context import (
    Context,
    ContextPathError,
    Identity,
    LeafConfig,
    Scope,
    ScopeBinding,
    leaf,
)
from slyme.context.store import _SharedEntry
from slyme.execution import await_result
from slyme.node import node


def test_shared_declaration_compatibility() -> None:
    declaration = {"item": leaf(scoped=False)}
    ctx = Context()
    first = ctx.declare(declaration)
    second = ctx.declare({"item": leaf(scoped=False)})
    entry = ctx.entry_def("item")
    assert entry.config == LeafConfig(scoped=False)
    assert leaf().config == LeafConfig(scoped=True)
    ctx.set("item", 1)
    with pytest.raises(ValueError, match="Conflicting path configurations"):
        ctx.declare({"rolled_back": leaf(), "item": leaf()})
    with pytest.raises(ContextPathError):
        ctx.entry_def("rolled_back")
    first()
    assert entry.alive and ctx.get("item") == 1
    second()
    assert not entry.alive
    ctx.declare({"item": leaf()})
    assert not ctx.exists("item")
    assert ctx.entry_def("item") is not entry
    ctx.dispose()


def test_shared_assignment_is_store_owned_and_never_indexes_scopes() -> None:
    root = Context()
    root.declare({"settings": {"shared": leaf(scoped=False), "private": leaf()}})
    path = "settings.shared"
    entry = root._store._entry(path)
    writer, reader = root.derive(), root.derive()
    binding = reader.binding(path)
    assert binding is not None and binding.blocked
    assert writer.binding(path) is binding
    assert tuple(writer.identities(path)) == (binding.identity,)
    assert tuple(reader.identities(path, Scope(), local=True)) == (binding.identity,)
    assert not reader.exists(path, local=True)
    assert root._store._entries[path] is entry
    writer.set(path, None)
    writer.set("settings.private", 5)
    assert reader.binding(path) is root.binding(path, writer.scope) is binding
    assert reader.get(path, local=True) is None
    assert reader.get("settings", local=True).flatten(local=True) == {path: None}
    assert reader.to_dict("settings") == {"shared": None}
    assert not reader.exists("settings.private")
    reader.set(path, "changed")
    assert writer.get(path) == root.get(path) == "changed"
    scope = writer.scope
    writer.dispose()
    reader.dispose()
    assert root.get(path) == "changed"
    restored = root.fork(scope=scope)
    assert restored.binding(path) is binding
    assert restored.get(path) == "changed"
    assert not restored.exists("settings.private")
    restored.delete(path)
    assert not root.exists(path) and root.binding(path) is binding
    assert all(path not in usage.paths for usage in root._store._scope_usages.values())
    root.dispose()


@pytest.mark.parametrize("binding", [None, Identity(), ScopeBinding(blocked=True)])
def test_shared_fields_reject_binding_before_changes_to_a_live_scope(binding) -> None:
    root = Context()
    root.declare({"a": leaf(), "b": leaf(scoped=False)})
    compose = root.get("$.tree.data.rules")
    child = root.derive()
    for write in (False, True):
        if write:
            root.set("b", 7)
        before = root.binding("b")
        with pytest.raises(ContextPathError, match="Shared path 'b'"):
            child.bind("b", binding)
        with pytest.raises(ContextPathError, match="Shared path 'b'"):
            child.fork(bindings={"a": Identity(), "b": binding})
        assert child.binding("a") is None
        assert compose.binding(child.scope) is None
        assert child.binding("b") is before
        with pytest.raises(ContextPathError, match="Shared path"):
            root.derive(bindings={"b": binding})
        assert root.children == (child,)
    assert child.get("b") == 7
    root.dispose()


def test_shared_registration_owner_rollback_and_path_reuse() -> None:
    root = Context()
    provider = leaf(mode="register", scoped=False)
    withdraw = root.declare(
        {"service": provider, "other": provider, "local": leaf(mode="register")}
    )
    owner, peer = root.derive(), root.derive()
    binding = owner.binding("service")
    assert binding is not None and peer.binding("service") is binding
    assert not peer.exists("service")
    first = owner.register("service", 1)
    assert peer.get("service", local=True) == 1
    with pytest.raises(ContextPathError, match="existing"):
        node(lambda: [2, 3, 4]).to(["local", "other", "service"])(peer)
    assert not peer.exists("local") and not owner.exists("other")
    assert owner.get("service") == 1
    first()
    assert peer.binding("service") is binding
    peer.register("service", 5)
    first()
    owner.dispose()
    assert root.get("service") == 5
    peer.dispose()
    assert not root.exists("service")
    old = root.register("service", 6)
    withdraw()
    root.declare({"service": provider})
    root.register("service", 7)
    old()
    assert root.binding("service") is not binding
    assert root.get("service") == 7
    root.dispose()


def test_shared_container_delete_checks_all_modes_before_writing() -> None:
    root = Context()
    root.declare(
        {
            "g": {
                "value": leaf(scoped=False),
                "reg": leaf(mode="register", scoped=False),
            }
        }
    )
    child = root.derive()
    child.set("g.value", 1)
    with pytest.raises(ContextPathError, match="mode"):
        root.set("g.reg", 3)
    with pytest.raises(ContextPathError, match="mode"):
        root.delete("g")
    with pytest.raises(ContextPathError, match="mode"):
        root.register("g.value", 3)
    assert child.get("g.value") == 1
    root.dispose()


@pytest.mark.parametrize("release", ["withdrawal", "root"])
def test_one_declaration_two_roots_and_retained_disposers(release) -> None:
    class Payload:
        pass

    scope = Scope()
    left, right = Context(scope=scope), Context(scope=scope)
    declaration = {"service": leaf(mode="register", scoped=False)}
    withdraw = left.declare(declaration)
    right.declare(declaration)
    payload = Payload()
    ptr = weakref.ref(payload)
    old = left.register("service", payload)
    del payload
    assert not right.exists("service")
    other = right.register("service", "right")
    assert left.binding("service") is not right.binding("service")
    gc.collect()
    assert ptr() is not None
    if release == "withdrawal":
        withdraw()
        assert "service" not in left.entry_defs
    left.dispose()
    gc.collect()
    assert ptr() is None
    old()
    assert right.get("service") == "right"
    other()
    right.dispose()
    withdraw()


def test_shared_slot_ignores_scope_lifetime_but_rejects_binding_changes() -> None:
    entry = _SharedEntry()
    scope = Scope()
    fixed = entry.binding(scope)
    assert fixed.blocked
    entry._write(scope, "alive")
    for binding in (None, ScopeBinding()):
        with pytest.raises(ContextPathError, match="fixed binding"):
            entry.check_binding(scope, "value", binding)
    entry.release_scope(scope)
    entry.restore_scope(scope)
    assert not entry.scopes
    assert entry.binding(scope) is fixed
    assert entry.get(scope) == "alive"


async def test_shared_registration_visible_until_owner_withdrawal() -> None:
    root = Context()
    root.declare({"service": leaf(mode="register", scoped=False)})
    owner = root.derive()
    owner.register("service", "live")

    async def cleanup():
        assert root.get("service") == "live"

    owner.effect(lambda: cleanup)
    await await_result(owner.dispose())
    assert not root.exists("service")
    await await_result(root.dispose())

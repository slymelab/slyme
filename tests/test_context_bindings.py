from __future__ import annotations

import gc
import weakref

import pytest

from slyme.context import Context, ContextPathError, Identity, Scope, ScopeBinding, leaf
from slyme.context.store import _MISSING, _ScopedEntry


def test_binding_distinguishes_saved_identity_from_active_scope_ownership() -> None:
    shared_identity = Identity("shared", blocked=True)
    binding = _ScopedEntry()
    left, right = Scope(), Scope()
    assert not binding._scope_bindings
    assert binding.scopes == ()
    binding.replace_binding(left, None, ScopeBinding(shared_identity))
    binding.replace_binding(right, None, ScopeBinding(shared_identity))
    binding._write(left, "value")
    snapshot = binding.scopes
    assert set(snapshot) == {left, right}

    binding.release_scope(left)
    assert left in binding._scope_bindings
    assert binding.scopes == (right,)
    assert set(snapshot) == {left, right}
    binding.restore_scope(left)
    assert set(binding.scopes) == {left, right}
    binding.release_scope(right)
    assert binding.get(left) == "value"
    binding.release_scope(left)
    assert binding.scopes == ()
    assert left in binding._scope_bindings

    binding.clear()
    assert not binding._scope_bindings


def test_rebinding_the_same_identity_preserves_the_registration() -> None:
    ctx = Context()
    ctx.declare({"service": leaf(mode="register")})
    identity = Identity(blocked=True)
    ctx.bind("service", identity)
    remove = ctx.register("service", None)

    replacement = ScopeBinding(identity)
    ctx.bind("service", replacement)
    ctx.bind("service", replacement)
    assert ctx.binding("service") is replacement
    assert ctx.get("service") is None
    remove()
    assert not ctx.exists("service")
    ctx.dispose()


def test_replacing_a_binding_releases_only_the_previous_storage() -> None:
    root = Context()
    root.declare({"value": leaf()})
    root.set("value", "old")
    original = root.binding("value")
    root.bind("value", Identity())
    root.set("value", "new")
    assert not root.derive(bindings={"value": original}).exists("value", local=True)
    assert root.get("value") == "new"
    root.dispose()


def test_binding_local_get_neither_inherits_nor_creates_an_identity() -> None:
    binding = _ScopedEntry()
    parent = Scope()
    child = parent.fork()
    binding._write(parent, "inherited")
    assert binding.get(child) == "inherited"
    assert binding.get(child, local=True) is _MISSING
    assert child not in binding._scope_bindings
    binding.clear()


@pytest.mark.parametrize("scoped", [False, True])
def test_competing_writer_cannot_change_a_registration(scoped: bool) -> None:
    root = Context()
    root.declare({"service": leaf(mode="register", scoped=scoped)})
    bindings = {"service": Identity()} if scoped else None
    owner = root.derive(bindings=bindings)
    peer = root.derive(bindings=bindings)
    remove = owner.register("service", "original")

    with pytest.raises(ContextPathError, match="existing local"):
        peer.register("service", "replacement")
    with pytest.raises(ContextPathError, match="assign"):
        peer.set("service", "replacement")
    with pytest.raises(ContextPathError, match="assign"):
        peer.delete("service")
    assert peer.get("service", local=True) == "original"

    remove()
    peer.register("service", "new")
    remove()
    owner.dispose()
    assert peer.get("service") == "new"
    root.dispose()


@pytest.mark.parametrize("scoped", [False, True])
def test_retained_disposer_releases_writer_scope_after_context_disposal(scoped):
    root = Context()
    root.declare({"value": leaf(mode="register", scoped=scoped)})
    writer = root.derive()
    ref = weakref.ref(writer.scope)
    remove = writer.register("value", 1)
    writer.dispose()
    del writer
    gc.collect()
    assert ref() is None
    assert not root.exists("value")
    root.register("value", 2)
    remove()
    assert root.get("value") == 2
    root.dispose()


def test_registration_disposer_replays_failure_without_repeating_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = Context()
    ctx.declare({"service": leaf(mode="register")})
    remove = ctx.register("service", "installed")
    identity = ctx.binding("service").identity
    original = _ScopedEntry._withdraw
    failure = ValueError("cleanup failed")
    calls = []

    def fail(self, identity, token):
        calls.append(identity)
        original(self, identity, token)
        raise failure

    with monkeypatch.context() as patch:
        patch.setattr(_ScopedEntry, "_withdraw", fail)
        for _ in range(2):
            with pytest.raises(ValueError) as caught:
                remove()
            assert caught.value is failure
    assert calls == [identity]
    assert not ctx.exists("service")
    ctx.dispose()


@pytest.mark.parametrize("scoped", [False, True])
def test_withdrawing_the_declaration_releases_data_before_registration_cleanup(scoped):
    class Payload:
        pass

    ctx = Context()
    declaration = {"value": leaf(mode="register", scoped=scoped)}
    undeclare = ctx.declare(declaration)
    payload = Payload()
    reference = weakref.ref(payload)
    remove = ctx.register("value", payload)
    del payload
    undeclare()
    gc.collect()
    assert reference() is None

    ctx.declare(declaration)
    ctx.register("value", "new")
    remove()
    assert ctx.get("value") == "new"
    ctx.dispose()


def test_shared_identity_has_one_current_value_and_a_persistent_barrier() -> None:
    shared_identity = Identity("shared", blocked=True)
    root = Context()
    root.declare({"value": leaf()})
    root.set("value", "root")
    left = root.derive(
        bindings={"value": ScopeBinding((shared_identity,), blocked=False)}
    )
    right = root.derive(
        bindings={"value": ScopeBinding((shared_identity,), blocked=False)}
    )
    left.set("value", "original")
    binding = root._store._entry("value")
    right.set("value", "updated")
    assert left.get("value") == "updated"
    assert right.get("value") == "updated"
    assert len(binding._data) == 2
    assert shared_identity.blocked

    right.delete("value")
    assert not left.exists("value")
    assert not right.exists("value")
    assert shared_identity.blocked
    assert root.get("value") == "root"
    right.set("value", None)
    left.dispose()
    assert right.get("value") is None
    right.dispose()
    assert len(binding._data) == 1
    assert shared_identity not in binding._data
    root.dispose()


def test_shared_value_does_not_retain_its_disposed_writers_scope() -> None:
    shared_identity = Identity("shared", blocked=True)
    root = Context()
    root.declare({"value": leaf()})
    writer = root.derive(
        bindings={"value": ScopeBinding((shared_identity,), blocked=False)}
    )
    reader = root.derive(
        bindings={"value": ScopeBinding((shared_identity,), blocked=False)}
    )
    writer.set("value", "retained")
    scope_ref = weakref.ref(writer.scope)
    writer.dispose()
    del writer
    gc.collect()
    assert scope_ref() is None
    assert reader.get("value") == "retained"
    root.dispose()


@pytest.mark.parametrize("operation", ["set", "delete", "remove"])
def test_replacing_or_removing_a_value_releases_it(operation: str) -> None:
    class Payload:
        pass

    ctx = Context()
    mode = "register" if operation == "remove" else "assign"
    ctx.declare({"value": leaf(mode=mode)})
    value = Payload()
    reference = weakref.ref(value)
    if operation == "remove":
        remove = ctx.register("value", value)
        remove()
        ctx.register("value", "new")
        remove()
    else:
        ctx.set("value", value)
        if operation == "delete":
            ctx.delete("value")
            assert not ctx.exists("value")
        ctx.set("value", "new")
    del value
    gc.collect()
    assert reference() is None
    assert ctx.get("value") == "new"
    ctx.dispose()


def test_identity_reuse_preserves_the_barrier_but_not_the_old_value() -> None:
    identity = Identity("shared", blocked=True)
    root = Context()
    root.declare({"value": leaf()})
    root.set("value", "root")
    writer = root.derive(bindings={"value": identity})
    writer.set("value", "old")
    writer.dispose()
    child = root.derive(bindings={"value": identity})
    assert not child.exists("value")
    child.set("value", "new")
    assert child.get("value") == "new"
    child.delete("value")
    assert not child.exists("value")
    root.dispose()


@pytest.mark.parametrize("value", [None, "child"])
def test_context_get_stops_at_value_or_barrier_without_creating_identities(
    monkeypatch: pytest.MonkeyPatch,
    value: str | None,
) -> None:
    shared_identity = Identity("shared", blocked=True)
    root = Context()
    root.declare({"value": leaf()})
    root.set("value", "root")
    left = root.derive(
        bindings={"value": ScopeBinding((shared_identity,), blocked=False)}
    )
    root.derive(bindings={"value": ScopeBinding((shared_identity,), blocked=False)})
    unbound = Scope(parent=left.scope)
    child = root.fork(scope=unbound.fork())
    child.set("value", value)
    binding = root._store._entry("value")
    seen: list[Scope] = []
    original = binding._scope_bindings.get
    identities_before = dict(binding._scope_bindings)

    def record(
        scope: Scope, default: ScopeBinding | None = None
    ) -> ScopeBinding | None:
        seen.append(scope)
        return original(scope, default)

    with monkeypatch.context() as patch:
        patch.setattr(binding._scope_bindings, "get", record)
        assert child.get("value") == value
        assert seen == [child.scope]

        child.delete("value")
        seen.clear()
        assert binding.get(child.scope) is _MISSING
        assert seen == [child.scope, unbound, left.scope]

        seen.clear()
        assert binding.get(child.scope, local=True) is _MISSING
        assert seen == [child.scope]
    assert dict(binding._scope_bindings) == identities_before
    root.dispose()

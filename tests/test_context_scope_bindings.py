from __future__ import annotations

import gc
import weakref

import pytest

from slyme.context import Context, ContextPathError, Identity, Scope, ScopeBinding, leaf
from slyme.context.store import _ScopedEntry, _Store
from slyme.execution import await_result
from slyme.utils.exception import BaseExceptionGroup


def test_scope_lifetime_uses_entry_contract_not_concrete_type(monkeypatch) -> None:
    class DelegatingEntry:
        def __init__(self):
            self.inner = _ScopedEntry()

        def __getattr__(self, name):
            return getattr(self.inner, name)

    root = Context()
    monkeypatch.setattr(
        "slyme.context.store._make_entry", lambda config: DelegatingEntry()
    )
    remove = root.declare({"item": leaf()})
    identity = Identity()
    first = root.derive(bindings={"item": identity})
    first.set("item", "old")
    first.dispose()

    writer = root.derive(bindings={"item": identity})
    assert not writer.exists("item")
    writer.set("item", "new")
    restored = root.fork(scope=first.scope)
    writer.dispose()
    assert restored.get("item") == "new"

    usage = root._store._scope_usages[restored.scope]
    assert usage.paths == {"item"}
    remove()
    assert not usage.paths
    root.dispose()


def test_binding_selects_a_local_write_identity_without_copying_values() -> None:
    root = Context()
    other = Context()
    path = "store.files"
    try:
        for ctx in (root, other):
            ctx.declare({"store": {"files": leaf(mode="register")}})
        assert root.binding(path) is None
        root.register(path, "default")
        source = root.derive()
        assert source.get(path) == "default"
        assert source.binding(path) is None
        remove = source.register(path, "source")
        saved = source.scope
        binding = root.binding("store.files", saved)
        assert binding is not None and binding is source.fork().binding(path)
        assert other.binding(path, saved) is None

        route = ScopeBinding([Identity(), binding.identity], blocked=True)
        reader = root.derive(bindings={path: route})
        assert reader.binding(path) is route
        assert not reader.exists(path, local=True)
        assert reader.get(path) == "source"
        undo = reader.register(path, "wrapper")
        assert reader.get(path) == "wrapper"
        assert source.get(path) == "source"
        undo()
        remove()
        assert not reader.exists(path)
        assert source.binding(path) is binding
        source.dispose()
        assert root.binding(path, scope=saved) is binding
        with pytest.raises(RuntimeError, match="disposed"):
            source.binding(path, root.scope)
        for path in ("store", "unknown"):
            with pytest.raises(ContextPathError):
                root.binding(path)
    finally:
        other.dispose()
        root.dispose()


def test_scope_release_is_sparse_and_saved_scopes_restore_their_bindings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shared_identity = Identity("shared", blocked=True)

    class NoScan(dict):
        def __iter__(self):
            pytest.fail("Scope lifecycle must not scan the path index.")

        keys = items = values = __iter__

    root = Context()
    root.declare({f"value{i}": leaf() for i in range(100)})
    for i in range(100):
        root.set(f"value{i}", i)
    previous = root.derive(
        bindings={"value0": ScopeBinding((shared_identity,), blocked=False)}
    )
    saved_scope = previous.scope
    previous.dispose()
    writer = root.derive(
        bindings={"value0": ScopeBinding((shared_identity,), blocked=False)}
    )
    writer.set("value0", "retained")
    binding = root._store._entry("value0")
    restored: list[tuple[_ScopedEntry, Scope]] = []
    released: list[tuple[_ScopedEntry, Scope]] = []
    restore = _ScopedEntry.restore_scope
    release = _ScopedEntry.release_scope

    def record_restore(self, scope):
        restored.append((self, scope))
        return restore(self, scope)

    def record_release(self, scope):
        released.append((self, scope))
        release(self, scope)

    with monkeypatch.context() as patch:
        patch.setattr(root._store, "_entries", NoScan(root._store._entries))
        patch.setattr(_ScopedEntry, "restore_scope", record_restore)
        patch.setattr(_ScopedEntry, "release_scope", record_release)
        empty = root.fork(scope=root.scope.fork())
        assert empty.get("value1") == 1
        empty.dispose()
        assert restored == released == []

        reader = root.fork(scope=saved_scope.fork())
        assert restored == [(binding, saved_scope)]
        writer.dispose()
        assert reader.get("value0") == "retained"
        reader.dispose()
        assert released == [(binding, writer.scope), (binding, saved_scope)]
    root.dispose()


@pytest.mark.parametrize("operation", ["set", "register", "bind", "block"])
def test_first_binding_is_indexed_but_reads_are_not(operation: str) -> None:
    registration = operation == "register"
    root = Context()
    root.declare({"value": leaf(mode="register" if registration else "assign")})
    if registration:
        root.register("value", "root")
    else:
        root.set("value", "root")
    child = root.fork(scope=root.scope.fork())
    assert child.get("value") == "root"
    assert not root._store._scope_usages[child.scope].paths
    if operation == "block":
        child.bind("value", ScopeBinding(blocked=True))
    elif operation == "bind":
        child.bind("value", Identity())
    elif operation == "set":
        child.set("value", "child")
    else:
        remove = child.register("value", "child")

    binding = root._store._entry("value")
    assert root._store._scope_usages[child.scope].paths == {"value"}
    if registration:
        remove()
    else:
        child.set("value", "updated")
        child.delete("value")
    assert root._store._scope_usages[child.scope].paths == {"value"}
    child.dispose()
    assert binding.binding(child.scope).identity not in binding._data
    assert not root._store._scope_usages[child.scope].viewers
    assert root._store._scope_usages[child.scope].paths == {"value"}
    root.dispose()
    assert all(not usage.viewers for usage in root._store._scope_usages.values())


def test_reverse_index_does_not_keep_released_scopes_alive() -> None:
    root = Context()
    root.declare({"value": leaf()})
    children = [root.fork(scope=root.scope.fork()) for _ in range(100)]
    scope_refs = [weakref.ref(child.scope) for child in children]
    for child in children:
        child.set("value", "temporary")
        child.dispose()
    assert len(root._store._scope_usages) == 101
    assert not root._store._scope_usages[root.scope].paths
    del child
    children.clear()
    gc.collect()
    assert all(scope_ref() is None for scope_ref in scope_refs)
    assert set(root._store._scope_usages) == {root.scope}
    assert not root._store._scope_usages[root.scope].paths
    root.dispose()


def test_reverse_index_does_not_retain_withdrawn_declaration_values() -> None:
    class Payload:
        pass

    root = Context()
    remove_declaration = root.declare({"value": leaf(mode="register")})
    payload = Payload()
    payload_ref = weakref.ref(payload)
    remove_value = root.register("value", payload)
    binding = root._store._entry("value")
    binding_ref = weakref.ref(binding)
    index = root._store._scope_usages[root.scope].paths
    del binding, payload
    remove_declaration()
    gc.collect()
    assert binding_ref() is not None
    assert not binding_ref()._data
    assert payload_ref() is None
    assert not index
    assert "value" not in root._store._entries

    root.declare({"value": leaf()})
    root.set("value", "new")
    remove_value()
    remove_value()
    gc.collect()
    assert binding_ref() is None
    assert index == {"value"}
    assert root._store._scope_usages[root.scope].paths is index
    assert root.get("value") == "new"
    root.dispose()


def test_withdrawal_detaches_store_indexes_before_redeclaring_the_path() -> None:
    root = Context()
    withdraw = root.declare({"value": leaf(mode="register")})
    child = root.fork(scope=root.scope.fork())
    entry = root._store._entry("value")

    class Payload:
        pass

    payload = Payload()
    payload_ref = weakref.ref(payload)
    remove = root.register("value", payload)
    remove_child = child.register("value", "old child")
    del payload
    withdraw()
    gc.collect()
    assert payload_ref() is None
    assert "value" not in root._store._entries
    assert all(
        "value" not in usage.paths for usage in root._store._scope_usages.values()
    )
    assert not entry._scope_bindings
    assert entry.scopes == ()

    root.declare({"value": leaf()})
    child.set("value", "new")
    remove()
    remove_child()
    assert child.get("value") == "new"
    new_entry = root._store._entry("value")
    assert new_entry is not entry
    assert root._store._scope_usages[child.scope].paths == {"value"}
    child.dispose()
    assert not root.exists("value")
    root.dispose()


def test_shared_scope_indexes_remain_local_to_each_application() -> None:
    scope = Scope()
    declaration = {"value": leaf()}
    left = Context(scope=scope)
    left.declare(declaration)
    left.set("value", "left")
    right = Context(scope=scope)
    right.declare(declaration)
    right.set("value", "right")
    assert left._store._scope_usages is not right._store._scope_usages
    assert left._store._scope_usages[scope].paths == {"value"}
    assert right._store._scope_usages[scope].paths == {"value"}
    assert (
        left._store._scope_usages[scope].paths
        is not right._store._scope_usages[scope].paths
    )
    left.dispose()
    assert right.get("value") == "right"
    assert right._store._scope_usages[scope].paths
    right.dispose()


def test_new_scopes_do_not_scan_declaration_entries() -> None:
    class NoScan(dict):
        def values(self):
            pytest.fail("A new Scope must not scan application declarations.")

    root = Context()
    root.declare({"value": leaf()})
    root.set("value", 1)
    root._store._entries = NoScan(root._store._entries)
    child = root.fork(scope=root.scope.fork())
    child.set("value", 2)
    child.dispose()
    root.dispose()


def test_store_retains_saved_identities_across_a_gap_without_viewers() -> None:
    shared_identity = Identity("shared", blocked=True)
    store = _Store()
    store.declare({"value": leaf()})
    first, second = Scope(), Scope()
    viewer = object()
    entry = store._entry("value")
    store.acquire_scope(viewer, first)
    store.bind(first, "value", shared_identity)
    store.set(first, "value", "old")
    usage = store._scope_usages[first]
    store.release_scope(viewer, first)
    assert not usage.viewers
    assert usage.paths == {"value"}
    assert store._scope_usages[first] is usage
    assert store._entry("value") is entry
    assert not entry._data

    store.acquire_scope(viewer, second)
    store.bind(second, "value", shared_identity)
    store.set(second, "value", "new")
    store.acquire_scope(viewer, first)
    assert store._scope_usages[first] is usage
    assert store._scope_usages[first].paths == {"value"}
    store.release_scope(viewer, second)
    assert store.get(first, "value") == "new"
    store.release_scope(viewer, first)
    assert not entry._data
    assert store._entry("value") is entry
    store.dispose()
    assert not store._entries
    assert all(not usage.viewers for usage in store._scope_usages.values())


def test_saved_scope_history_prunes_withdrawn_declaration_generations() -> None:
    class Payload:
        pass

    root = Context()
    scope = root.scope.fork()
    old_entries = []
    for _ in range(20):
        withdraw = root.declare({"temporary": leaf()})
        child = root.fork(scope=scope)
        payload = Payload()
        payload_ref = weakref.ref(payload)
        child.set("temporary", payload)
        old_entry = root._store._entry("temporary")
        old_entries.append(weakref.ref(old_entry))
        del payload
        child.dispose()
        withdraw()
        assert not old_entry.definition.alive
        assert old_entry.binding(scope) is None
        assert not root._store._scope_usages[scope].viewers
        assert payload_ref() is None

    del old_entry
    root.declare({"temporary": leaf()})
    root.set("temporary", "parent")
    reader = root.fork(scope=scope)
    assert not root._store._scope_usages[scope].paths
    assert reader.get("temporary") == "parent"
    assert not reader.exists("temporary", local=True)
    gc.collect()
    assert all(reference() is None for reference in old_entries)
    root.dispose()


@pytest.mark.parametrize("failure_after_restore", [False, True])
@pytest.mark.parametrize("shared", [False, True])
def test_sparse_restore_failure_rolls_back_all_recorded_bindings(
    monkeypatch: pytest.MonkeyPatch, failure_after_restore: bool, shared: bool
) -> None:
    shared_identity = Identity("shared", blocked=True)
    root = Context()
    paths = ("first", "second", "third")
    root.declare({path: leaf() for path in paths})
    config = ScopeBinding((shared_identity,), blocked=False)
    previous = root.derive(bindings={path: config for path in paths})
    scope = previous.scope
    previous.dispose()
    if shared:
        writer = root.derive(bindings={path: config for path in paths})
        for path in paths:
            writer.set(path, path)
    assert root._store._scope_usages[scope].paths == set(paths)
    restored = []
    original = _ScopedEntry.restore_scope
    failure = ValueError("second binding failed")

    def fail_second(binding, restored_scope):
        restored.append(binding)
        if len(restored) == 2:
            if failure_after_restore:
                original(binding, restored_scope)
            raise failure
        return original(binding, restored_scope)

    with monkeypatch.context() as patch:
        patch.setattr(_ScopedEntry, "restore_scope", fail_second)
        with pytest.raises(ValueError) as caught:
            root.fork(scope=scope)
    assert caught.value is failure
    assert len(restored) == 2
    assert not root._store._scope_usages[scope].viewers
    assert root._store._scope_usages[scope].paths == set(paths)
    for path in paths:
        assert root._store._entry(path).scopes == ((writer.scope,) if shared else ())
    reader = root.fork(scope=scope)
    if shared:
        writer.dispose()
        assert [reader.get(path) for path in paths] == list(paths)
    else:
        assert all(reader.binding(path) is config for path in paths)
        assert not any(reader.exists(path) for path in paths)
    root.dispose()


def test_restore_failure_skips_stale_paths_in_an_unvisited_ancestor(
    monkeypatch,
) -> None:
    root = Context()
    root.declare({"kept": leaf()})
    withdraw = root.declare({"gone": leaf(), "changed": leaf(), "new": leaf()})
    parent = root.derive()
    for path in ("gone", "changed", "new"):
        parent.set(path, "old")
    child = parent.derive()
    child.set("kept", 1)
    child.dispose()
    parent.dispose()
    withdraw()
    root.declare({"changed": {}, "new": leaf()})

    def fail(self, scope):
        raise ValueError("cannot restore")

    with monkeypatch.context() as patch:
        patch.setattr(_ScopedEntry, "restore_scope", fail)
        with pytest.raises(ValueError, match="cannot restore"):
            root.fork(scope=child.scope)
    assert not root._store._scope_usages[parent.scope].viewers
    reader = root.fork(scope=child.scope)
    assert not root._store._scope_usages[parent.scope].paths
    assert reader.binding("kept") is not None
    assert reader.binding("new", parent.scope) is None
    root.dispose()


def test_scope_usage_lifecycle_requires_only_point_lookups() -> None:
    class PointLookupOnly(weakref.WeakKeyDictionary):
        def __iter__(self):
            pytest.fail("Scope lifecycle must not enumerate usage records.")

        def __len__(self):
            pytest.fail("Scope lifecycle must not count usage records.")

        keys = items = values = __iter__

    root = Context()
    withdraw = root.declare({"value": leaf()})
    root._store._scope_usages = PointLookupOnly(root._store._scope_usages)
    entry = root._store._entry("value")
    entry._scope_bindings = PointLookupOnly()
    scope = root.scope.fork()
    for _ in range(2):
        child = root.fork(scope=scope)
        child.set("value", 1)
        child.dispose()
        assert not root._store._scope_usages[scope].viewers
        assert root._store._scope_usages[scope].paths == {"value"}
    root.set("value", 2)
    withdraw()
    assert not root._store._scope_usages[root.scope].paths
    assert entry.binding(scope) is None
    root.fork(scope=scope)
    assert not root._store._scope_usages[scope].paths
    root.dispose()


def test_idle_scope_restores_only_surviving_bindings_after_path_reuse() -> None:
    root = Context()
    root.declare({"kept": leaf()})
    paths = ("gone", "container", "shared", "scoped")
    withdraw = root.declare({path: leaf() for path in paths})
    child = root.derive()
    scope = child.scope
    for path in (*paths, "kept"):
        child.set(path, 1)
    kept = child.binding("kept")
    child.dispose()
    withdraw()
    root.declare(
        {
            "container": {},
            "shared": leaf(scoped=False),
            "scoped": leaf(),
        }
    )
    root.set("shared", 2)
    reader = root.fork(scope=scope.fork())
    assert root._store._scope_usages[scope].paths == {"kept"}
    assert reader.binding("kept", scope) is kept
    assert reader.binding("scoped", scope) is None
    assert reader.binding("shared", scope) is root.binding("shared")
    assert reader.get("shared") == 2
    assert not reader.exists("kept") and not reader.exists("scoped")
    reader.dispose()
    assert root.get("shared") == 2
    root.dispose()


def test_container_deletion_includes_shared_leaves_without_acquiring_scopes() -> None:
    root = Context()
    root.declare(
        {
            "group": {
                "local": leaf(),
                "inherited": leaf(),
                "shared": leaf(scoped=False),
                "unset": leaf(scoped=False),
            },
            "other": leaf(),
        }
    )
    root.set("group.local", 1)
    root.set("group.inherited", 2)
    root.set("group.shared", 3)
    child = root.derive()
    child.set("group.local", 4)
    child.set("other", 5)
    fixed = child.binding("group.unset")
    child.delete("group")
    assert (
        child.to_dict("group") == root.to_dict("group") == {"local": 1, "inherited": 2}
    )
    assert child.get("other") == 5
    assert not root.exists("group.shared")
    assert fixed is not None and root.binding("group.unset") is fixed
    assert child._store._scope_usages[child.scope].paths == {"group.local", "other"}
    root.dispose()


def test_delete_keeps_shared_identity_ownership_without_a_prior_write() -> None:
    shared_identity = Identity("shared", blocked=True)
    root = Context()
    root.declare({"group": {"value": leaf()}})
    reader = root.derive(
        bindings={"group.value": ScopeBinding((shared_identity,), blocked=False)}
    )
    writer = root.derive(
        bindings={"group.value": ScopeBinding((shared_identity,), blocked=False)}
    )
    writer.set("group.value", "old")
    reader.delete("group")
    assert not reader.exists("group.value")
    assert reader._store._scope_usages[reader.scope].paths == {"group.value"}
    writer.set("group.value", "new")
    writer.dispose()
    assert reader.get("group.value") == "new"
    reader.delete("group.value")
    assert not reader.exists("group.value")
    assert reader._store._scope_usages[reader.scope].paths == {"group.value"}
    root.dispose()


def test_declaration_withdrawal_cleans_every_scope_before_path_reuse() -> None:
    shared_identity = Identity("shared", blocked=True)
    root = Context()
    withdraw = root.declare({"value": leaf()})
    store = root._store
    left = root.fork(scope=root.scope.fork())
    right = root.fork(scope=root.scope.fork())
    writer = left.derive(
        bindings={"value": ScopeBinding((shared_identity,), blocked=False)}
    )
    saved = writer.scope
    writer.set("value", "old")
    writer.dispose()
    left.set("value", "left")
    right.set("value", "right")
    old_entry = store._entry("value")
    withdraw()
    assert not left._store._scope_usages[left.scope].paths
    assert not right._store._scope_usages[right.scope].paths
    assert "value" not in root._store._entries
    assert not old_entry._data

    root.declare({"value": leaf()})
    new_writer = left.derive(
        bindings={"value": ScopeBinding((shared_identity,), blocked=False)}
    )
    new_writer.set("value", "new")
    reader = left.fork(scope=saved)
    assert not left._store._scope_usages[saved].paths
    assert not reader.exists("value")
    reader.dispose()
    assert new_writer.get("value") == "new"
    left.dispose()
    assert store.entry_def("").alive
    right.dispose()
    root.dispose()
    assert not store._entries and not store._scope_usages


def test_declaration_retains_an_application_until_explicit_disposal() -> None:
    declaration = {"value": leaf()}
    root = Context()
    root.declare(declaration)
    root.set("value", object())
    store = root._store
    root_ref = weakref.ref(root)
    del root
    gc.collect()
    assert root_ref() is not None
    assert store.entry_def("").alive
    root_ref().dispose()
    gc.collect()
    assert root_ref() is None
    assert not store._entries and not store._scope_usages


def test_only_the_root_disposes_its_store() -> None:
    left = Context()
    right = Context()
    store = left._store
    initial_effects = tuple(left._lifecycle._effects)
    child = left.fork()
    grandchild = child.fork()
    assert store is child._store is grandchild._store
    assert store is not right._store
    child.dispose()
    assert store.entry_def("").alive
    assert tuple(left._lifecycle._effects) == initial_effects
    assert not grandchild._lifecycle._effects
    left.dispose()
    assert not store._entries and not store._scope_usages
    assert right.entry_def("").alive
    right.dispose()
    right.dispose()
    assert not right._store._entries and not right._store._scope_usages


def test_failed_declaration_leaves_the_created_context_available() -> None:
    ctx = Context()
    ctx.declare({"value": leaf()})
    with pytest.raises(ValueError, match="Conflicting"):
        ctx.declare({"temporary": leaf(), "value": leaf(mode="register")})
    assert ctx.entry_def("").alive
    assert ctx._store._scope_usages[ctx.scope].viewers == {ctx}
    with pytest.raises(KeyError):
        ctx.entry_def("temporary")
    ctx.set("value", 1)
    assert ctx.get("value") == 1
    ctx.dispose()


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_failed_root_cleanup_disposes_the_store(
    asynchronous: bool,
) -> None:
    root = Context()
    declaration = root._store
    failure = ValueError("cleanup failed")

    def cleanup():
        raise failure

    async def async_cleanup():
        cleanup()

    root.effect(lambda: async_cleanup if asynchronous else cleanup)
    with pytest.raises(BaseExceptionGroup) as raised:
        await await_result(root.dispose())
    assert raised.value.exceptions == (failure,)
    assert not declaration._entries and not declaration._scope_usages


def test_same_path_uses_current_declaration_in_the_callers_root() -> None:
    scope = Scope()
    left, right = Context(scope=scope), Context(scope=scope)
    declaration = {"value": leaf()}
    withdraw = left.declare(declaration)
    right.declare(declaration)
    old = left.entry_def("value")
    other = right.entry_def("value")
    left.set("value", "old")
    right.set("value", "other")
    withdraw()
    left.declare(declaration)
    current = left.entry_def("value")
    assert not old.alive and other.alive
    assert current is not old and current is not other
    assert not left.exists("value")
    left.set("value", "new")
    assert left.get("value") == "new"
    assert right.get("value") == "other"
    left.dispose()
    assert not current.alive and other.alive
    right.dispose()


def test_rejected_writes_do_not_create_bindings() -> None:
    root = Context()
    root.declare({"x": leaf(), "service": leaf(mode="register")})
    with pytest.raises(ContextPathError, match="service"):
        root.set("service", 3)
    with pytest.raises(ContextPathError, match="x"):
        root.register("x", 4)
    assert root.binding("x") is None
    assert root.binding("service") is None
    assert not root._store._scope_usages[root.scope].paths
    root.dispose()


def test_bind_changes_shared_scope_without_moving_ownership() -> None:
    root = Context()
    root.declare({"x": leaf(), "y": leaf()})
    root.set("x", "parent")
    root.set("y", "other")
    reader = root.derive()
    writer = reader.fork(bindings={"x": ScopeBinding(blocked=True)})
    usage = root._store._scope_usages[reader.scope]
    assert usage.paths == {"x"}
    assert not reader.exists("x")
    assert writer.bind("x", None) is None
    assert not usage.paths
    assert reader.binding("x") is None
    assert reader.get("x") == "parent"
    assert reader.get("y") == "other"
    writer.bind("x", ScopeBinding(blocked=True))
    writer.dispose()
    assert usage.paths == {"x"}
    assert not reader.exists("x")
    with pytest.raises(RuntimeError, match="disposed"):
        assert writer.bind("x", None) is None
    root.dispose()


@pytest.mark.parametrize("retain", [True, False])
def test_registration_protects_its_write_identity_until_withdrawal(
    retain: bool,
) -> None:
    root = Context()
    root.declare({"service": leaf(mode="register")})
    remove = root.register("service", None)
    route = root.binding("service")
    old = route.identity
    replacement = Identity()
    if retain:
        reader = root.derive(bindings={"service": old})
    peer = root.fork()
    for target in (None, replacement, [replacement, old]):
        with pytest.raises(ContextPathError, match="service"):
            peer.bind("service", target)
        assert root.binding("service") is route
        assert root.get("service", local=True) is None
        with pytest.raises(ContextPathError, match="existing local"):
            root.register("service", "duplicate")

    if retain:
        assert reader.get("service", local=True) is None
        reader.bind("service", None)
        reader.bind("service", old)
        reader.bind("service", replacement)
        reader.register("service", "other")
        assert root.get("service") is None
    remove()
    peer.bind("service", replacement)
    if retain:
        assert root.get("service") == "other"
        peer.bind("service", None)
    root.register("service", "new")
    remove()
    assert root.get("service") == "new"
    root.dispose()


def test_registration_allows_changes_to_fallbacks_and_parent_policy() -> None:
    root = Context()
    root.declare({"service": leaf(mode="register")})
    root.register("service", "parent")
    primary, secondary = Identity(), Identity()
    provider = root.derive(bindings={"service": secondary})
    provider.register("service", "secondary")
    writer = root.derive(bindings={"service": primary})
    remove = writer.register("service", "local")
    writer.bind("service", primary)
    route = ScopeBinding([primary, secondary], blocked=True)
    peer = writer.fork(bindings={"service": route})
    assert writer.binding("service") is route
    assert peer.get("service") == "local"
    with pytest.raises(ContextPathError, match="existing local"):
        peer.register("service", "duplicate")
    remove()
    assert not writer.exists("service", local=True)
    assert writer.get("service") == "secondary"
    provider.dispose()
    assert not writer.exists("service")
    peer.bind("service", None)
    assert writer.get("service") == "parent"
    root.dispose()


def test_registration_conflict_preflights_every_binding_in_a_shared_scope() -> None:
    root = Context()
    root.declare(
        {
            "kept": leaf(),
            "new": leaf(),
            "service": leaf(mode="register"),
        }
    )
    root.set("kept", "original")
    owner = root.fork()
    owner.register("service", "installed")
    kept, service = root.binding("kept"), root.binding("service")
    bindings = {"kept": None, "new": Identity(), "service": Identity()}
    for construct in (
        lambda: root.fork(bindings=bindings),
        lambda: Context(parent=root, scope=owner.scope, bindings=bindings),
    ):
        with pytest.raises(ContextPathError, match="service"):
            construct()
        assert root.children == (owner,)
        assert root.binding("kept") is kept
        assert root.get("kept") == "original"
        assert root.binding("new") is None
        assert root.binding("service") is service
        assert root.get("service") == "installed"
        assert root._store._scope_usages[root.scope].paths == {"kept", "service"}
    owner.dispose()
    root.fork(bindings=bindings)
    assert root.binding("service").identity is bindings["service"]
    root.dispose()


def test_bind_preflights_inputs_without_losing_old_values() -> None:
    root = Context()
    root.declare({"x": leaf()})
    root.set("x", 1)
    with pytest.raises(ContextPathError):
        root.fork(bindings={"x": Identity(), "missing": None})
    with pytest.raises(ValueError, match="writable Identity"):
        root.bind("x", [])
    assert root.get("x") == 1
    root.dispose()


def test_fork_normalizes_the_whole_mapping_before_mutating_a_live_scope() -> None:
    root = Context()
    root.declare({"group": {"x": leaf(), "y": leaf()}})
    reader = root.derive()
    reader.set("group.x", "original")
    original = reader.binding("group.x")
    usage = root._store._scope_usages[reader.scope]
    with pytest.raises(ValueError, match="writable Identity"):
        reader.fork(bindings={"group.x": None, "group.y": iter(())})
    assert usage.paths == {"group.x"}
    assert usage.viewers == {reader}
    assert reader.binding("group.x") is original
    assert reader.get("group.x") == "original"
    assert reader.binding("group.y") is None
    identity = Identity()
    child = reader.fork(bindings={"group.x": None, "group.y": iter([identity])})
    assert usage.paths == {"group.y"}
    assert reader.binding("group.x") is None
    assert child.binding("group.y").identity is identity
    root.dispose()


def test_store_disposal_clears_idle_bindings_and_invalidates_definitions() -> None:
    store = _Store()
    store.declare({"group": {"value": leaf(), "shared": leaf(scoped=False)}})
    snapshot = store.entry_defs
    scope, viewer = Scope(), object()
    store.acquire_scope(viewer, scope)
    store.bind(scope, "group.value", Identity())
    store.set(scope, "group.shared", 1)
    entry = store._entry("group.value")
    identity = weakref.ref(entry.binding(scope).identity)
    store.release_scope(viewer, scope)
    assert store._scope_usages[scope].paths == {"group.value"}
    assert identity() is not None
    store.dispose()
    assert entry.binding(scope) is None
    assert identity() is None
    assert not store._scope_usages
    assert not store.entry_defs
    assert not any(definition.alive for definition in snapshot.values())


def test_rebinding_releases_values_only_after_the_last_scope_leaves() -> None:
    class Payload:
        pass

    root = Context()
    root.declare({"x": leaf(), "y": leaf()})
    shared = Identity()
    root.bind("x", shared)
    reader = root.derive(bindings={"x": shared})
    x, y = Payload(), Payload()
    x_ref, y_ref = weakref.ref(x), weakref.ref(y)
    root.set("x", x)
    root.set("y", y)
    del x, y
    root.bind("x", None)
    root.bind("y", Identity())
    gc.collect()
    assert y_ref() is None
    assert reader.get("x", local=True) is x_ref()
    reader.bind("x", None)
    gc.collect()
    assert x_ref() is None
    root.dispose()

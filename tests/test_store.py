from __future__ import annotations

import asyncio
import gc
import weakref
from dataclasses import FrozenInstanceError
from itertools import permutations
from typing import Any, get_type_hints

import pytest

from slyme.context import (
    ContainerConfig,
    Context,
    ContextPathError,
    DeclarationTree,
    EntryDef,
    LeafConfig,
    Metadata,
    ScopeBinding,
    container,
    leaf,
)
from slyme.context.store import (
    _ContainerEntry,
    _LeafEntry,
    _ScopedEntry,
    _SharedEntry,
    _Store,
)
from slyme.execution import await_result


def test_declaration_tree_resolves_in_context_and_store_signatures() -> None:
    tree: DeclarationTree = {"group": {"value": leaf()}}
    hint = get_type_hints(Context.declare)["declaration"]
    assert hint == get_type_hints(_Store.declare)["declaration"]
    ctx = Context()
    ctx.declare(tree)
    assert ctx.entry_def("group.value").alive
    ctx.dispose()


def test_store_entry_enforces_requested_roles() -> None:
    store = _Store()
    store.declare({"group": {"value": leaf()}})
    for path, role in (
        ("", "container"),
        ("group", "container"),
        ("group.value", "leaf"),
    ):
        expected = store._entries[path].definition
        assert store.entry_def(path) is expected
        assert store.entry_def(path, role=None) is expected
        assert store.entry_def(path, role=role) is expected
        wrong_role = "leaf" if role == "container" else "container"
        with pytest.raises(ContextPathError, match=f"{role}, not a {wrong_role}"):
            store.entry_def(path, role=wrong_role)

    missing = "missing"
    with pytest.raises(ContextPathError) as caught:
        store.entry_def(missing)
    assert caught.value.args == ("Context path 'missing' is not declared.",)
    assert isinstance(caught.value.__cause__, KeyError)
    assert caught.value.__cause__.args == ("missing",)


def test_public_entries_expose_root_container_and_leaf_metadata() -> None:
    root_marker, group_marker, leaf_marker = Metadata(), Metadata(), Metadata()
    store = _Store()
    store.declare(
        {
            "": container(metadata={"app.root": root_marker}),
            "group": {
                "": container(metadata={"app.group": group_marker}),
                "value": leaf(metadata={"app.leaf": leaf_marker}),
                "empty": {},
            },
        }
    )
    entries = store.entry_defs
    assert tuple(entries) == ("", "group", "group.value", "group.empty")
    assert all(entry.alive for entry in entries.values())
    with pytest.raises(TypeError):
        entries["group"] = entries[""]
    with pytest.raises(TypeError):
        del entries["group"]
    assert isinstance(entries[""].config, ContainerConfig)
    assert isinstance(entries["group.empty"].config, ContainerConfig)
    assert entries[""].metadata == {"app.root": root_marker}
    assert entries["group"].metadata == {"app.group": group_marker}
    definition = store.entry_def("group.value")
    assert definition is entries["group.value"]
    assert not hasattr(definition, "path")
    assert isinstance(definition.config, LeafConfig)
    assert definition.metadata == {"app.leaf": leaf_marker}


def test_entry_defs_snapshot_keeps_live_definitions() -> None:
    first_marker, second_marker = Metadata(), Metadata()
    store = _Store()
    first = store.declare({"value": leaf(metadata={"first": first_marker})})
    snapshot = store.entry_defs
    entry = store.entry_def("value")
    cached = entry.metadata
    second = store.declare({"value": leaf(metadata={"second": second_marker})})
    third = store.declare({"other": leaf()})
    assert snapshot["value"] is entry
    assert "other" in store.entry_defs and "other" not in snapshot
    assert entry.metadata == {"first": first_marker, "second": second_marker}
    assert cached == {"first": first_marker}
    second()
    assert entry.alive
    assert entry.metadata == cached
    third()
    first()
    assert snapshot == {"": store.entry_def(""), "value": entry}
    assert store.entry_defs == {"": store.entry_def("")}
    assert not entry.alive
    with pytest.raises(LookupError, match="no longer declared"):
        _ = entry.config
    with pytest.raises(KeyError, match="value"):
        store.entry_def("value")
    remove_new = store.declare({"value": leaf()})
    assert store.entry_def("value") is not entry
    assert snapshot["value"] is entry
    assert not entry.alive
    with pytest.raises(LookupError, match="no longer declared"):
        _ = entry.config
    remove_new()


def test_entry_def_and_entry_defs_do_not_read_configs(monkeypatch) -> None:
    store = _Store()
    store.declare({"value": leaf()})
    original = store.entry_defs

    def unexpected_config_read(self):
        pytest.fail("Entry lookup must not read configs.")

    with monkeypatch.context() as patch:
        patch.setattr(EntryDef, "config", property(unexpected_config_read))
        assert store.entry_defs == original
        for path, entry in original.items():
            assert store.entry_def(path) is entry


def test_entry_def_is_frozen_and_rejects_conflicting_config_without_mutation() -> None:
    config = leaf()
    entry = EntryDef()
    assert not entry.alive
    identity_map = {entry: "binding"}
    entry._declare(("plugin", 1), config)
    cached = entry.config
    with pytest.raises(ValueError, match="Conflicting path configurations"):
        entry._declare("conflicting", leaf(mode="register"))
    assert entry._declarations == {("plugin", 1): config}
    assert entry.config is cached
    with pytest.raises(FrozenInstanceError):
        entry.config = LeafConfig()
    with pytest.raises(FrozenInstanceError):
        entry.metadata = {}
    with pytest.raises(FrozenInstanceError):
        entry.alive = False
    assert weakref.ref(entry)() is entry
    assert identity_map[entry] == "binding"
    entry._undeclare(("plugin", 1))
    assert not entry.alive
    assert entry._declarations == {}


def test_declaration_disposer_only_withdraws_its_own_claim() -> None:
    ctx = Context()
    declaration = leaf(metadata={"docs": Metadata()})
    first = ctx.declare({"value": declaration})
    second = ctx.declare({"value": declaration})
    entry = ctx.entry_def("value")
    first()
    first()
    assert entry.config is declaration.config
    assert entry.metadata["docs"] is declaration.metadata["docs"]
    second()
    assert not entry.alive
    with pytest.raises(LookupError):
        _ = entry.config

    ctx.declare({"value": leaf()})
    first()
    assert ctx.entry_def("value").alive
    ctx.dispose()
    second()


def test_store_withdrawal_and_binding_cleanup_do_not_read_config(
    monkeypatch,
) -> None:
    root = Context()
    store = root._store
    declaration: DeclarationTree = {
        "group": {"value": leaf(), "owned": leaf(mode="register")}
    }
    first = root.declare(declaration)
    second = root.declare(declaration)
    left = root.fork(scope=root.scope.fork())
    left.set("group.value", "left")
    right = root.fork(scope=root.scope.fork())
    right.set("group.value", "right")
    remove_owned = left.register("group.owned", "owned")
    child = left.derive(bindings={"group.value": ScopeBinding(blocked=True)})
    child.set("group.value", "child")

    def unexpected_config_read(self):
        raise AssertionError("Cleanup read config")

    with monkeypatch.context() as patch:
        patch.setattr(EntryDef, "config", property(unexpected_config_read))
        first()
        second()
        second()
        remove_owned()
        left.dispose()
        right.dispose()
        root.dispose()
    assert not store._entries
    assert not left._store._entries and not right._store._entries
    assert not store._scope_usages


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_context_owned_cleanup_does_not_read_config(
    monkeypatch, asynchronous: bool
) -> None:
    root = Context()
    declaration: DeclarationTree = {"group": {"value": leaf(mode="register")}}
    root.declare(declaration)
    root.register("group.value", "root")
    child = root.fork(scope=root.scope.fork())
    child.declare(declaration)
    child.register("group.value", "child")

    async def cleanup():
        await asyncio.sleep(0)

    if asynchronous:
        child.effect(lambda: cleanup)

    def unexpected_config_read(self):
        raise AssertionError("Context cleanup read config")

    with monkeypatch.context() as patch:
        patch.setattr(EntryDef, "config", property(unexpected_config_read))
        await await_result(root.dispose())
        await await_result(root.dispose())
    assert not root._store._entries
    assert all(not usage.viewers for usage in root._store._scope_usages.values())
    assert not root._lifecycle._effects


def test_failed_declaration_rolls_back_new_and_overlapping_paths() -> None:
    ctx = Context()
    ctx.declare({"stable": leaf(), "group": {"existing": leaf()}})
    ctx.set("stable", 1)
    previous = ctx.entry_defs
    with pytest.raises(ValueError, match="Conflicting path configurations"):
        ctx.declare(
            {
                "stable": leaf(),
                "group": {
                    "first": leaf(),
                    "nested": {"last": leaf()},
                    "existing": leaf(mode="register"),
                },
            }
        )
    assert ctx.entry_defs == previous
    assert ctx.get("stable") == 1
    assert ctx.to_dict("group") == {}
    ctx.dispose()


def test_store_tracks_contributions_without_replacing_runtime_bindings() -> None:
    first_marker, second_marker = Metadata(), Metadata()
    ctx = Context()
    ctx.declare({"blocked": leaf()})
    store = ctx._store
    first = leaf(metadata={"first": first_marker})
    second = leaf(metadata={"second": second_marker})
    remove_first = store.declare({"value": first})
    entry = store._entry("value")
    definition = entry.definition
    ctx.set("value", "runtime value")
    with pytest.raises(ValueError, match="Conflicting path configurations"):
        store.declare({"value": second, "blocked": leaf(mode="register")})
    assert definition.config is first.config
    assert definition.metadata == first.metadata
    assert list(definition._declarations.values()) == [first]

    remove_second = store.declare({"value": second})
    assert store._entry("value") is entry
    assert definition.metadata == {"first": first_marker, "second": second_marker}
    assert list(definition._declarations.values()) == [first, second]
    assert ctx.get("value") == "runtime value"
    snapshot = definition.metadata
    remove_first()
    assert definition.config is second.config
    assert definition.metadata == second.metadata
    assert ctx.get("value") == "runtime value"
    assert snapshot == {
        "first": first_marker,
        "second": second_marker,
    }
    remove_second()
    assert not definition.alive
    assert_indexes(store, {"blocked"})
    assert "value" not in store._entries
    ctx.dispose()


def test_stores_own_independent_indexes_and_roots():
    left, right = _Store(), _Store()
    assert left.entry_def("") is not right.entry_def("")
    assert left._entries[""] is not right._entries[""]
    assert left._entries is not right._entries
    assert left._scope_usages is not right._scope_usages


def test_store_initial_declaration_is_not_retained() -> None:
    class Declaration(dict):
        pass

    declaration = Declaration({"group": {"value": leaf()}})
    source_ref = weakref.ref(declaration)
    store = _Store()
    store.declare(declaration=declaration)
    del declaration
    gc.collect()
    assert source_ref() is None
    assert_indexes(store, {"group", "group.value"})


def test_context_joins_path_segments_by_content_not_formatting() -> None:
    class Key(str):
        def __format__(self, spec: str) -> str:
            return "other"

    group, value = Key("group"), Key("value")
    ctx = Context()
    ctx.declare({"group": {"other": leaf()}})
    ctx.set("group.other", 2)
    remove = ctx.declare({group: {"other": leaf(), value: leaf()}})
    ctx.set("group.value", 1)
    assert ctx.get(group).get(value) == 1
    assert ctx.flatten(group) == {"group.other": 2, "group.value": 1}
    remove()
    assert ctx.flatten(group) == {"group.other": 2}
    ctx.dispose()


def test_store_normalizes_dicts_without_changing_input() -> None:
    class DeclarationDict(dict):
        pass

    group = DeclarationDict({"value": leaf(), "empty": {}, "": container()})
    declaration: DeclarationTree = {"left": group, "right": group}
    store = _Store()
    remove = store.declare(declaration)

    assert tuple(declaration) == ("left", "right")
    assert tuple(group) == ("value", "empty", "")
    assert group["empty"] == {}
    assert declaration["left"] is declaration["right"] is group
    left = store._entries[""].children["left"]
    assert tuple(left.children) == ("value", "empty")
    assert not left.children["empty"].children
    assert_indexes(
        store,
        {"left", "left.value", "left.empty", "right", "right.value", "right.empty"},
    )
    group["late"] = leaf()
    assert "left.late" not in store._entries
    remove()
    assert_indexes(store, set())


def test_store_validates_the_entire_declaration_before_registering(monkeypatch):
    store = _Store()
    store.declare({"stable": leaf()})
    original = EntryDef._declare
    registered = []

    def declare(self, declaration_id, config):
        registered.append(self)
        original(self, declaration_id, config)

    monkeypatch.setattr(EntryDef, "_declare", declare)
    with pytest.raises(ValueError, match="Invalid Context key"):
        store.declare({"new": leaf(), "nested": {"invalid.path": leaf()}})
    assert registered == []
    assert_indexes(store, {"stable"})


def test_store_declares_containers_before_children_and_releases_in_reverse(
    monkeypatch,
) -> None:
    store = _Store()
    released = []
    original = EntryDef._undeclare

    def undeclare(self, declaration_id):
        released.append(self)
        original(self, declaration_id)

    monkeypatch.setattr(EntryDef, "_undeclare", undeclare)
    remove = store.declare(
        {
            "group": {"value": leaf(), "empty": {}, "": container()},
            "last": leaf(),
            "": container(),
        }
    )
    paths = ("", "group", "group.value", "group.empty", "last")
    assert tuple(store.entry_defs) == paths
    expected = [store._entry(path).definition for path in reversed(paths)]
    remove()
    assert released == expected
    assert_indexes(store, set())


def test_store_order_across_batches():
    store = _Store()
    store.declare({"left": {"first": leaf()}})
    store.declare({"right": {"value": leaf()}})
    remove = store.declare({"left": {"last": leaf(), "empty": {}}})
    assert tuple(store.entry_defs) == (
        "",
        "left",
        "left.first",
        "right",
        "right.value",
        "left.last",
        "left.empty",
    )
    remove()
    assert_indexes(store, {"left", "left.first", "right", "right.value"})


def assert_indexes(store: _Store, paths: set[str]) -> None:
    entries = store._entries
    tree_entries = {}

    def collect(entry: _ContainerEntry | _LeafEntry, path: str) -> None:
        tree_entries[path] = entry
        if isinstance(entry, _ContainerEntry):
            for key, child in entry.children.items():
                collect(child, f"{path}.{key}" if path else key)

    collect(entries[""], "")
    assert entries == tree_entries
    if "$" in entries:
        paths = paths | {
            "$",
            "$.tree",
            "$.tree.data",
            "$.tree.data.rules",
            "$.eval",
            "$.eval.handlers",
            "$.inspection",
            "$.inspection.tree_rules",
        }
    assert set(entries) == paths | {""}
    for path, entry in entries.items():
        assert store._entry(path) is entry
        assert entry.definition.alive


@pytest.mark.parametrize("declare_order", tuple(permutations(("a", "a.b", "a.b.c"))))
@pytest.mark.parametrize("withdraw_order", tuple(permutations(("a", "a.b", "a.b.c"))))
def test_overlapping_declarations_keep_their_ancestors_until_last_withdrawal(
    declare_order, withdraw_order
) -> None:
    ctx = Context()
    baseline = ctx.entry_defs
    declarations = {
        "a": {"a": {}},
        "a.b": {"a": {"b": {}}},
        "a.b.c": {"a": {"b": {"c": leaf()}}},
    }
    removals = {}
    for path in declare_order:
        removals[path] = ctx.declare(declarations[path])
    ctx.set("a.b.c", 1)
    definitions = ctx.entry_defs

    for path in withdraw_order:
        removals.pop(path)()
        if "a.b.c" in removals:
            assert ctx.to_dict("a") == {"b": {"c": 1}}
        elif "a.b" in removals:
            assert ctx.to_dict("a") == {"b": {}}
        elif "a" in removals:
            assert ctx.to_dict("a") == {}
        else:
            assert "a" not in ctx.keys()
        for name in declarations:
            alive = any(p == name or p.startswith(name + ".") for p in removals)
            assert definitions[name].alive is alive
            if alive:
                assert ctx.entry_def(name) is definitions[name]
    assert ctx.entry_defs == baseline
    ctx.dispose()


def test_conflict_at_an_existing_leaf_rolls_back_earlier_subtrees() -> None:
    ctx = Context()
    ctx.declare({"blocked": leaf()})
    ctx.set("blocked", 1)
    store = ctx._store
    entries = dict(store._entries)
    owners = {
        path: dict(entry.definition._declarations) for path, entry in entries.items()
    }
    with pytest.raises(ValueError, match="Conflicting path configurations") as caught:
        ctx.declare(
            {
                "temporary": {"nested": {"leaf": leaf()}},
                "blocked": {"child": leaf()},
            }
        )
    caught.match("Context path 'blocked'")
    assert store._entries == entries
    assert tuple(store._entries[""].children) == ("$", "blocked")
    for path, entry in entries.items():
        assert entry.definition._declarations == owners[path]
    assert ctx.get("blocked") == 1
    ctx.dispose()


def test_store_indexes_share_entries_through_overlapping_declarations() -> None:
    store = _Store()
    left = store.declare({"group": {"left": leaf(), "empty": {}}})
    right = store.declare({"group": {"right": leaf()}})
    duplicate = store.declare({"group": {"left": leaf()}})
    group = store._entry("group")
    left_entry = store._entry("group.left")
    assert_indexes(store, {"group", "group.left", "group.right", "group.empty"})
    assert len(group.definition._declarations) == 3
    assert len(left_entry.definition._declarations) == 2

    left()
    assert_indexes(store, {"group", "group.left", "group.right"})
    assert store._entry("group.left") is left_entry
    duplicate()
    assert_indexes(store, {"group", "group.right"})
    assert store._entry("group") is group
    right()
    assert_indexes(store, set())


def test_store_redeclaration_does_not_retain_old_index_entries() -> None:
    store = _Store()
    old_entries = []
    for _ in range(100):
        remove = store.declare({"group": {"value": leaf()}})
        old = store._entry("group.value")
        old_entries.append(weakref.ref(old))
        remove()
        assert_indexes(store, set())
        replace = store.declare({"group": {"value": leaf()}})
        current = store.entry_def("group.value")
        assert current.alive and store.entry_def("group.value") is current
        assert_indexes(store, {"group", "group.value"})
        replace()
    del old
    gc.collect()
    assert all(entry() is None for entry in old_entries)


def test_store_index_and_tree_stay_unchanged_after_conflict() -> None:
    store = _Store()
    store.declare({"group": {"value": leaf()}})
    original = store._entry("group.value")
    claims = original.definition._declarations.copy()
    declaration: DeclarationTree = {
        "added": leaf(),
        "group": {"value": leaf(mode="register")},
    }
    with pytest.raises(ValueError, match="Conflicting"):
        store.declare(declaration)
    assert_indexes(store, {"group", "group.value"})
    assert original.definition._declarations == claims


def test_context_uses_flat_declaration_lookup_for_declared_paths(monkeypatch) -> None:
    store = _Store()
    store.declare({"group": {"nested": {"value": leaf()}}})
    path = "group.nested.value"
    ctx = Context()
    ctx.declare({"group": {"nested": {"value": leaf()}}})

    def unexpected_tree_lookup(*args, **kwargs):
        raise AssertionError("Declared leaf lookup must not traverse the store tree")

    with monkeypatch.context() as patch:
        patch.setattr(_Store, "_container", unexpected_tree_lookup)
        assert store._entry("group") is store._entries["group"]
        ctx.set(path, 1)
        assert ctx.get("group.nested.value") == 1
        ctx.set("group.nested.value", 2)
        assert ctx.get(path) == 2
        ctx.delete(path)
        assert not ctx.exists(path)
    ctx.dispose()


def test_store_entries_include_unset_leaves_but_context_keys_exclude_them():
    ctx = Context()
    ctx.declare({"group": {"left": leaf(), "right": leaf()}})
    ctx.set("group.right", 2)
    assert tuple(ctx._store._entries[""].children["group"].children) == (
        "left",
        "right",
    )
    assert ctx.get("group").keys() == ("right",)
    ctx.dispose()


def test_store_root_survives_overlapping_declarations_and_repeated_inputs() -> None:
    store = _Store()
    root = store._entry("")
    initial_claims = root.definition._declarations.copy()
    assert store.entry_defs == {"": root.definition}
    assert_indexes(store, set())

    remove = store.declare({"": container(), "group": {"value": leaf()}})
    duplicate = store.declare({"group": {"value": leaf()}})
    assert store._entry("") is root
    remove()
    assert_indexes(store, {"group", "group.value"})
    duplicate()
    assert_indexes(store, set())
    assert store._entry("") is root
    assert root.definition._declarations == initial_claims


@pytest.mark.parametrize("source_first", [False, True])
def test_independent_roots_and_claims_are_independent(source_first: bool) -> None:
    source = _Store()
    declaration = {"group": {"value": leaf()}}
    remove_source = source.declare(declaration)
    target = _Store()
    remove_target = target.declare(declaration)
    assert source.entry_def("") is not target.entry_def("")
    if source_first:
        remove_source()
        assert_indexes(source, set())
        assert_indexes(target, {"group", "group.value"})
        remove_target()
    else:
        remove_target()
        assert_indexes(target, set())
        assert_indexes(source, {"group", "group.value"})
        remove_source()
    assert_indexes(source, set())
    assert_indexes(target, set())


def test_invalid_root_config_and_recursive_input_leave_existing_declaration_unchanged() -> (
    None
):
    store = _Store()
    store.declare({"stable": leaf()})
    root = store._entry("")
    claims = root.definition._declarations.copy()
    with pytest.raises(TypeError, match=r"empty key.*container\(\)"):
        store.declare({"": leaf(), "new": leaf()})

    cyclic: dict[str, Any] = {}
    cyclic["child"] = cyclic
    with pytest.raises(RecursionError):
        store.declare({"new": leaf(), "cycle": cyclic})
    assert_indexes(store, {"stable"})
    assert root.definition._declarations == claims


def test_store_root_does_not_keep_its_store_alive() -> None:
    store = _Store()
    root = store._entry("")
    claims = root.definition._declarations.copy()
    remove = store.declare({})
    declaration_ref = weakref.ref(store)
    del store
    gc.collect()
    assert declaration_ref() is not None
    remove()
    del remove
    gc.collect()
    assert declaration_ref() is None
    assert root.definition._declarations == claims


@pytest.mark.parametrize("scoped", [True, False])
def test_store_creates_the_single_storage_entity_before_first_write(scoped):
    root = Context()
    child = root.derive()
    remove = child.declare({"group": {"field": leaf(scoped=scoped)}})
    store = root._store
    entry = store._entries["group.field"]
    group = store._entries[""].children["group"]
    assert group is store._entries["group"]
    assert isinstance(group, _ContainerEntry)
    assert group.children["field"] is entry
    assert isinstance(entry, _LeafEntry)
    assert isinstance(entry, _ScopedEntry if scoped else _SharedEntry)
    assert isinstance(entry.definition, EntryDef)
    assert isinstance(group.definition, EntryDef)
    assert entry.definition is not group.definition
    assert not root.exists(path="group.field")
    assert (child.binding(path="group.field") is None) is scoped
    child.set(path="group.field", value=42)
    assert child.get("group.field") == 42
    assert root.exists("group.field") is not scoped
    assert ("group.field" in store._scope_usages[child.scope].paths) is scoped
    definition = root.entry_def(path="group.field")
    assert definition is entry.definition
    assert definition is child.entry_def(path="group.field")
    assert definition is store.entry_def("group.field")
    assert root.entry_defs["group.field"] is definition
    assert store.entry_defs["group"] is group.definition
    for name in (
        "path",
        "parts",
        "value",
        "get",
        "set",
        "delete",
        "bind",
        "token",
        "binding",
        "register",
        "clear",
        "view",
    ):
        assert not hasattr(definition, name)
    assert not hasattr(entry, "parts")
    assert not hasattr(entry, "path")
    assert not hasattr(child.get("group"), "_parts")
    remove()
    assert not definition.alive
    with pytest.raises(LookupError):
        _ = definition.metadata
    assert "group.field" not in store._scope_usages[child.scope].paths
    root.dispose()


@pytest.mark.parametrize("scoped", [False, True])
def test_retained_definition_survives_gc_without_retaining_runtime_data(scoped):
    class Payload:
        pass

    ctx = Context()
    marker = Metadata()
    ctx.declare({"item": leaf(scoped=scoped, metadata={"docs": marker})})
    value = Payload()
    ctx.set("item", value)
    snapshot = ctx.entry_defs
    root = ctx.entry_def("")
    definition = ctx.entry_def("item")
    refs = [
        weakref.ref(o)
        for o in (
            value,
            ctx,
            ctx._store,
            ctx._store._entry(""),
            ctx._store._entry("item"),
        )
    ]
    del value, ctx
    gc.collect()
    assert all(pointer() is None for pointer in refs)
    # Garbage collection is not declaration withdrawal or explicit disposal.
    assert snapshot[""] is root and snapshot["item"] is definition
    assert root.alive and definition.alive
    assert definition.config == LeafConfig(scoped=scoped)
    assert definition.metadata["docs"] is marker


@pytest.mark.parametrize("bad", [".x", "x.", "x..y"])
def test_view_rejects_invalid_relative_paths(bad):
    root = Context()
    root.declare({"group": {"value": leaf()}})
    root.set("group.value", 1)
    view = root.get("group")
    with pytest.raises(ValueError, match="Invalid Context path"):
        view.get(bad, None)
    root.dispose()


def test_root_finalization_invalidates_retained_entries_and_snapshots():
    root = Context()
    remove = root.declare({"group": {"value": leaf()}})
    root.set("group.value", 1)
    snapshot = root.entry_defs
    root_entry = weakref.ref(root._store._entries[""])
    entry = root._store._entry("group.value")
    assert snapshot["group.value"] is entry.definition
    root.dispose()
    assert not entry.definition.alive and not entry._data
    assert not any(definition.alive for definition in snapshot.values())
    with pytest.raises(LookupError):
        _ = snapshot[""].config
    with pytest.raises(LookupError):
        _ = snapshot["group.value"].metadata
    assert not root._store._entries and root_entry() is None
    remove()
    with pytest.raises(RuntimeError, match="disposed"):
        root.declare({})
    with pytest.raises(RuntimeError, match="disposed"):
        root.fork()

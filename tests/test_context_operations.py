from __future__ import annotations

from typing import Any, Literal

import pytest

from slyme.context import Context, Identity, Metadata, ScopeBinding, container, leaf
from slyme.context.core import ContextPathError
from slyme.context.store import _MISSING, _ScopedEntry
from slyme.node.eval import path_evaluator
from slyme.utils.exception import BaseExceptionGroup


def test_undeclared_paths_report_consistent_errors():
    path = "missing.path"
    ctx = Context()
    for operation in (
        lambda: ctx.entry_def(path),
        lambda: ctx.bind(path, None),
        lambda: ctx.get(path, None),
        lambda: ctx.flatten(path),
        lambda: ctx.exists(path),
        lambda: ctx.set(path, 1),
        lambda: ctx.delete(path),
        lambda: ctx.derive(bindings={path: ScopeBinding()}),
        lambda: ctx.derive(bindings={path: ScopeBinding(blocked=True)}),
    ):
        with pytest.raises(ContextPathError) as caught:
            operation()
        assert caught.value.args == ("Context path 'missing.path' is not declared.",)
        assert isinstance(caught.value.__cause__, KeyError)
        assert caught.value.__cause__.args == ("missing.path",)
    ctx.dispose()


def test_entry_lookup_does_not_materialize_metadata() -> None:
    ctx = Context()
    declaration = {"group": {"value": leaf()}}
    marker = Metadata()
    withdraw = ctx.declare(
        {
            "": container(metadata={"docs": marker}),
            "group": {
                "": container(metadata={"docs": marker}),
                "value": leaf(metadata={"docs": marker}),
            },
        }
    )
    ctx.declare(declaration)
    entries = {path: ctx.entry_def(path) for path in ("", "group", "group.value")}
    snapshots = {path: entry.metadata for path, entry in entries.items()}
    assert all(view == {"docs": marker} for view in snapshots.values())
    withdraw()
    assert all(view == {"docs": marker} for view in snapshots.values())

    for path, entry in entries.items():
        assert entry._metadata is None
        assert ctx.entry_def(path) is entry
        assert ctx.entry_def(path, role=None) is entry

        assert entry._metadata is None

    assert ctx.entry_def("group", role="container") is entries["group"]
    assert ctx.entry_def("group.value", role="leaf") is entries["group.value"]
    assert all(entry._metadata is None for entry in entries.values())
    assert all(entry.metadata == {} for entry in entries.values())
    ctx.dispose()


def test_container_reads_share_scope_visibility_and_empty_container_rules() -> None:
    root = Context()
    root.declare({"group": {"first": leaf(), "second": leaf()}})
    root.set("group.first", False)
    root.set("group.second", None)
    child = root.fork(scope=root.scope.fork())
    assert child.get("group").to_dict() == {"first": False, "second": None}
    assert tuple(child.keys("group")) == ("first", "second")
    assert child.to_dict("group") == {"first": False, "second": None}
    assert child.flatten() == root.flatten()
    view = child.get("group", "missing", local=True)
    assert view == child.get("group")
    assert view.get("first") is False
    assert child.exists("group", local=True)
    assert view.exists("", local=True)
    assert not view.exists("first", local=True)
    assert tuple(child.keys("group", local=True)) == ()
    assert child.to_dict("group", local=True) == {}
    assert child.flatten("group", local=True) == view.flatten(local=True) == {}

    child.set("group.second", [])
    assert child.get("group", local=True).to_dict(local=True) == {"second": []}
    assert child.to_dict("group") == {"first": False, "second": []}
    assert root.to_dict("group") == {"first": False, "second": None}
    root.dispose()


@pytest.mark.parametrize("local", [False, True])
def test_container_lookups_never_read_descendant_values(monkeypatch, local):
    root = Context()
    remove = root.declare({"box": {"empty": {}, "nested": {"leaf": leaf()}}})
    root.set("box.nested.leaf", "inherited")
    child = root.derive()

    def unexpected_read(*args, **kwargs):
        pytest.fail("Container lookup must not query descendant values.")

    with monkeypatch.context() as patch:
        patch.setattr(_ScopedEntry, "get", unexpected_read)
        view = child.get("box", None, local=local)
        assert view.exists("nested", local=local)
        assert view.get("nested", local=local).path == "box.nested"
        assert tuple(view.keys(local=local)) == ("empty", "nested")
        empty = view.get("empty", None, local=local)
        assert empty.exists("", local=local)
        assert tuple(empty.keys(local=local)) == ()
        assert empty.to_dict(local=local) == empty.flatten(local=local) == {}
    assert view.to_dict(local=local) == {
        "empty": {},
        "nested": {} if local else {"leaf": "inherited"},
    }
    assert view.flatten(local=local) == (
        {} if local else {"box.nested.leaf": "inherited"}
    )
    remove()
    with pytest.raises(ContextPathError, match="box.empty"):
        empty.exists("", local=local)
    root.dispose()


@pytest.mark.parametrize("missing", ["unset", "deleted", "sibling", "local", "barrier"])
def test_missing_values_use_internal_sentinel_and_public_defaults(missing: str) -> None:
    root = Context()
    root.declare({"group": {"value": leaf(), "present": leaf()}})
    if missing == "sibling":
        root.derive().set("group.value", "sibling")
    elif missing != "unset":
        root.set("group.value", "inherited")
    if missing == "deleted":
        root.delete("group.value")
    if missing == "barrier":
        child = root.derive(bindings={"group.value": ScopeBinding(blocked=True)})
    else:
        child = root.derive()
    child.set("group.present", None)
    local = missing == "local"
    path = "group.value"
    fallback = object()
    view = child.get("group")

    assert child._store.get(child.scope, path, local=local) is _MISSING
    assert not child.exists(path, local=local)
    assert child.get(path, fallback, local=local) is fallback
    assert child.get(path, None, local=local) is None
    assert view.get("value", fallback, local=local) is fallback
    assert tuple(child.keys("group", local=local)) == ("present",)
    assert child.to_dict("group", local=local) == {"present": None}
    assert view.flatten(local=local) == {"group.present": None}
    with pytest.raises(ContextPathError, match="group.value") as caught:
        child.get(path, local=local)
    assert caught.value.__cause__ is None
    root.dispose()


@pytest.mark.parametrize("value", [None, False, 0, "", [], {}])
def test_falsy_values_are_not_missing(value: Any) -> None:
    ctx = Context()
    ctx.declare({"group": {"value": leaf()}})
    ctx.set("group.value", value)
    path = "group.value"
    assert ctx._store.get(ctx.scope, path) is value
    assert ctx.get(path, object()) is value
    assert ctx.exists(path)
    assert ctx.exists("group")
    assert tuple(ctx.keys("group")) == ("value",)
    assert ctx.to_dict("group")["value"] is value
    ctx.dispose()


@pytest.mark.parametrize("failure", ["container", "undeclared", "register"])
def test_failed_assignment_leaves_all_values_unchanged(failure: str) -> None:
    declaration = {"a": leaf(), "b": leaf(mode="register"), "group": {}}
    ctx = Context()
    ctx.declare(declaration)
    ctx.set("a", 1)
    ctx.register("b", 2)
    target = {"container": "group", "undeclared": "missing", "register": "b"}[failure]
    with pytest.raises(ContextPathError):
        ctx.set(target, 4)
    assert ctx.to_dict() == {"$": ctx.get("$").to_dict(), "a": 1, "b": 2, "group": {}}
    ctx.dispose()


def test_set_updates_a_string_path() -> None:
    declaration = {"value": leaf()}
    ctx = Context()
    ctx.declare(declaration)
    ctx.set("value", 2)
    assert ctx.get("value") == 2
    ctx.set("value", 3)
    assert ctx.get("value") == 3
    ctx.dispose()


def test_keys_keep_all_containers_and_visible_leaves_in_declaration_order() -> None:
    root = Context()
    root.declare(
        {
            "group": {
                "first": {"unset": leaf(), "value": leaf()},
                "second": leaf(),
                "empty": {},
                "unset": leaf(),
            }
        }
    )
    root.set("group.second", None)
    root.set("group.first.value", False)
    child = root.fork(scope=root.scope.fork())
    child.set("group.second", [])
    view = child.get("group")
    assert (
        tuple(child.keys("group")) == tuple(view.keys()) == ("first", "second", "empty")
    )
    assert tuple(view.keys(local=True)) == ("first", "second", "empty")
    assert view.to_dict(local=True) == {"first": {}, "second": [], "empty": {}}
    assert view.flatten(local=True) == {"group.second": []}
    assert tuple(view.keys("first")) == ("value",)
    root.dispose()


def test_assignment_cannot_create_an_empty_registration() -> None:
    declaration = {"service": leaf(mode="register")}
    ctx = Context()
    ctx.declare(declaration)
    initial_effects = tuple(ctx._lifecycle._effects)
    with pytest.raises(ContextPathError, match="register"):
        ctx.set("service", object())
    assert ctx.binding("service") is None
    assert tuple(ctx._lifecycle._effects) == initial_effects
    ctx.dispose()


@pytest.mark.parametrize("target", ["group.service", "group", ""])
@pytest.mark.parametrize("installed", [False, True])
def test_deletion_rejects_registration_fields_before_changing_any_value(
    target: str, installed: bool
) -> None:
    declaration = {"group": {"value": leaf(), "service": leaf(mode="register")}}
    ctx = Context()
    ctx.declare(declaration)
    ctx.set("group.value", 1)
    if installed:
        ctx.register("group.service", None)
    before = ctx.flatten()
    with pytest.raises(ContextPathError, match="register"):
        ctx.delete(target)
    assert ctx.flatten() == before
    ctx.dispose()


def test_failed_update_keeps_the_explicitly_created_context_alive() -> None:
    root = Context()
    root.declare({"value": leaf(), "service": leaf(mode="register")})
    root.set("value", "original")
    child = root.fork()
    with pytest.raises(ContextPathError, match="register"):
        child.set("service", object())
    assert root.get("value") == "original"
    assert child in root.children
    assert root._store._scope_usages[root.scope].viewers == {root, child}
    child.set("value", "valid")
    assert root.get("value") == "valid"
    child.dispose()
    assert root._store._scope_usages[root.scope].viewers == {root}
    root.dispose()


def test_shared_identity_has_one_registration_and_allows_reinstallation() -> None:
    shared_identity = Identity("shared", blocked=True)
    declaration = {"service": leaf(mode="register")}
    root = Context()
    root.declare(declaration)
    root.register("service", "inherited")
    left = root.derive(
        bindings={"service": ScopeBinding((shared_identity,), blocked=False)}
    )
    right = root.derive(
        bindings={"service": ScopeBinding((shared_identity,), blocked=False)}
    )
    payload: list[str] = []
    remove = left.register("service", payload)
    with pytest.raises(ContextPathError, match="existing local"):
        right.register("service", object())
    assert not right._lifecycle._effects
    right.get("service").append("mutable payload")
    assert payload == ["mutable payload"]
    remove()
    assert not left.exists("service")
    assert not right.exists("service")
    right.register("service", "new")
    remove()
    left.dispose()
    assert right.get("service") == "new"
    assert root.get("service") == "inherited"
    root.dispose()


def test_set_replaces_existing_and_adds_new_assignments() -> None:
    ctx = Context()
    ctx.declare({"a": leaf(), "b": leaf()})
    ctx.set("a", "previous")
    ctx.set("a", "updated")
    ctx.set("b", "requested")
    assert ctx.to_dict() == {
        "$": ctx.get("$").to_dict(),
        "a": "updated",
        "b": "requested",
    }
    ctx.dispose()


def test_deleting_containers_only_removes_local_values() -> None:
    declaration = {"group": {"a": leaf(), "b": leaf()}}
    root = Context()
    root.declare(declaration)
    root.set("group.a", 1)
    root.set("group.b", 2)
    child = root.fork(scope=root.scope.fork())
    child.set("group.a", 3)
    child.set("group.b", 4)
    child.delete("group")
    assert child.to_dict(local=True) == {"$": root.get("$").to_dict(), "group": {}}
    assert (
        child.to_dict()
        == root.to_dict()
        == {"$": root.get("$").to_dict(), "group": {"a": 1, "b": 2}}
    )
    root.dispose()


def test_set_assigns_local_values_over_inheritance_and_barriers() -> None:
    declaration = {"service": leaf()}
    root = Context()
    root.declare(declaration)
    root.set("service", "root")
    child = root.fork(scope=root.scope.fork())
    isolated = root.derive(bindings={"service": ScopeBinding(blocked=True)})
    child.set("service", "child")
    isolated.set("service", "isolated")
    assert child.get("service") == "child"
    assert isolated.get("service") == "isolated"
    isolated.delete("service")
    assert not isolated.exists("service")
    isolated.set("service", "new")
    assert isolated.get("service") == "new"
    assert root.get("service") == "root"
    root.dispose()


def test_path_evaluator_groups_failures_in_input_order() -> None:
    declaration = {"empty": leaf()}
    ctx = Context()
    ctx.declare(declaration)
    with pytest.raises(BaseExceptionGroup) as caught:
        path_evaluator(ctx, ["empty", "undeclared"])
    assert len(caught.value.exceptions) == 2
    assert all(isinstance(error, ContextPathError) for error in caught.value.exceptions)
    assert "empty" in str(caught.value.exceptions[0])
    assert "undeclared" in str(caught.value.exceptions[1])
    ctx.dispose()


def test_view_reads_do_not_require_tree_configuration() -> None:
    ctx = Context()
    ctx.declare({"group": {"empty": leaf(), "present": leaf()}})
    child = ctx.derive()
    ctx.get("$.tree.data.rules").bind(child.scope, ScopeBinding(blocked=True))
    child.set("group.present", 1)
    assert not child.get("$.tree.data.rules").resolve(child.scope).handlers
    view = child.get("group")
    path = "group.present"

    assert view.get("present") == child.get(path) == 1
    assert not view.exists("empty")
    assert view.get("empty", None) is None
    assert tuple(view.keys()) == ("present",)
    assert view.to_dict() == {"present": 1}
    assert view.flatten() == {path: 1}
    with pytest.raises(ContextPathError, match="group.undeclared"):
        view.get("undeclared", None)
    with pytest.raises(ContextPathError, match="group.empty"):
        view.get("empty")
    ctx.dispose()


def test_path_evaluator_uses_get_in_input_order_and_preserves_container_views() -> None:
    seen: list[str] = []

    class RecordingContext(Context):
        def get(self, path, *args, **kwargs):
            seen.append(path)
            return super().get(path, *args, **kwargs)

    declaration = {"group": {"value": leaf()}}
    payload = [object()]
    ctx = RecordingContext()
    ctx.declare(declaration)
    ctx.set("group.value", payload)
    ctx.declare({"empty": {}})
    paths = ["group.value", "group", "empty"]
    value, view, empty = path_evaluator(ctx, paths)
    assert empty.to_dict() == {}
    assert seen == paths
    assert value is payload
    assert view.get("value") is payload
    ctx.dispose()


def test_view_flatten_preserves_visibility_and_context_lifetime_checks() -> None:
    root = Context()
    root.declare({"group": {"value": leaf()}})
    root.set("group.value", "inherited")
    child = root.fork(scope=root.scope.fork())
    view = child.get("group")
    path = "group.value"
    assert view.flatten() == {path: "inherited"}
    assert view.flatten(local=True) == {}
    child.set(path, "local")
    assert view.flatten(local=True) == {path: "local"}
    child.delete(path)
    assert view.flatten() == {path: "inherited"}
    root.delete(path)
    assert view.flatten() == {}
    root_view = root.get("")
    assert root_view.flatten() == root.get("$").flatten()
    child.dispose()
    with pytest.raises(RuntimeError, match="disposed"):
        view.flatten()
    root.dispose()
    with pytest.raises(RuntimeError, match="disposed"):
        root_view.flatten()


@pytest.mark.parametrize("local", [False, True])
def test_flatten_selects_a_container_and_preserves_absolute_paths(
    local: bool,
) -> None:
    path = "group"
    root = Context()
    root.declare(
        {
            "group": {"parent": leaf(), "child": leaf()},
            "other": leaf(),
        }
    )
    root.set("group.parent", "inherited")
    root.set("other", "excluded")
    child = root.fork(scope=root.scope.fork())
    payload = [object()]
    child.set("group.child", payload)
    expected: dict[str, Any] = {"group.child": payload}
    if not local:
        expected["group.parent"] = "inherited"
    assert child.flatten(path, local=local) == expected
    assert child.flatten(path, local=local)["group.child"] is payload
    assert child.flatten() == child.flatten("") == child.flatten("")
    with pytest.raises(ContextPathError, match="leaf, not a container"):
        child.flatten("group.child")
    root.dispose()


def test_view_flatten_forwards_the_prefix_to_context() -> None:
    calls = []

    class RecordingContext(Context):
        def flatten(self, path=None, *, local=False):
            calls.append((path, local))
            return super().flatten(path, local=local)

    ctx = RecordingContext()
    ctx.declare({"group": {"value": leaf()}})
    ctx.set("group.value", 1)
    assert ctx.get("group").flatten(local=True) == {"group.value": 1}
    assert calls == [("group", True)]
    ctx.dispose()


@pytest.mark.parametrize("mode", ["assign", "register"])
@pytest.mark.parametrize("block_mode", ["scope", "identity"])
def test_immutable_barriers_preserve_values_and_registration_tokens(
    mode: Literal["assign", "register"],
    block_mode: Literal["scope", "identity"],
) -> None:
    root = Context()
    root.declare({"value": leaf(mode=mode)})
    if mode == "assign":
        root.set("value", "parent")
    else:
        root.register("value", "parent")
    identity = Identity(blocked=block_mode == "identity")
    child = root.derive(
        bindings={"value": ScopeBinding((identity,), blocked=block_mode == "scope")}
    )
    assert not child.exists("value")
    if mode == "assign":
        child.set("value", "child")

        def remove() -> None:
            child.delete("value")

    else:
        remove = child.register("value", "child")
    assert child.get("value") == "child"
    remove()
    assert not child.exists("value")
    assert not child.exists("value")
    assert root.get("value") == "parent"
    root.dispose()


@pytest.mark.parametrize("mode", ["scope", "identity"])
def test_barrier_visibility_with_shared_identity_and_different_ancestry(
    mode: Literal["scope", "identity"],
) -> None:
    shared_identity = Identity("shared", blocked=mode == "identity")
    root = Context()
    root.declare({"value": leaf()})
    root.set("value", "root")
    left_parent = root.fork(scope=root.scope.fork())
    right_parent = root.fork(scope=root.scope.fork())
    left_parent.set("value", "left parent")
    right_parent.set("value", "right parent")
    owned = tuple(root._lifecycle._effects)
    left = left_parent.derive(
        bindings={"value": ScopeBinding((shared_identity,), blocked=mode == "scope")}
    )
    right = right_parent.derive(
        bindings={"value": ScopeBinding((shared_identity,), blocked=False)}
    )
    assert tuple(root._lifecycle._effects) == owned
    assert not left.exists("value")
    assert right.get("value", None) == ("right parent" if mode == "scope" else None)
    right.set("value", "shared value")
    assert left.get("value") == "shared value"
    assert left.get("value") == "shared value"
    left.delete("value")
    assert not left.exists("value")
    assert right.get("value", None) == ("right parent" if mode == "scope" else None)
    root.dispose()


@pytest.mark.parametrize("mode", ["scope", "identity"])
def test_configured_fork_indexes_a_stable_binding(
    mode: Literal["scope", "identity"],
) -> None:
    root = Context()
    root.declare({"value": leaf()})
    root.set("value", "parent")
    config = ScopeBinding(
        (Identity(blocked=mode == "identity"),), blocked=mode == "scope"
    )
    child = root.derive(bindings={"value": config})
    assert root._store._scope_usages[child.scope].paths == {"value"}
    assert child.binding("value") is config
    assert not child.exists("value")
    child.set("value", "child")
    assert child.binding("value") is config
    root.dispose()


def test_fork_rejects_missing_paths_and_preserves_existing_bindings() -> None:
    shared_identity = Identity("shared")
    original_identity = Identity("original")
    root = Context()
    root.declare({"a": leaf(), "b": leaf()})
    with pytest.raises(ContextPathError):
        root.derive(
            bindings={
                "a": ScopeBinding((shared_identity,), blocked=True),
                "missing": ScopeBinding(blocked=True),
            },
        )
    child = root.derive(
        bindings={
            "a": ScopeBinding((shared_identity,), blocked=True),
            "b": ScopeBinding((original_identity,), blocked=True),
        },
    )
    child.bind("b", shared_identity)
    assert child.binding("b").identity is shared_identity
    sibling = root.derive(
        bindings={"a": ScopeBinding((shared_identity,), blocked=False)},
    )
    child.set("a", "retained")
    assert sibling.get("a") == "retained"
    root.dispose()


@pytest.mark.parametrize("mode", ["scope", "identity"])
def test_disposed_context_rejects_configured_forks(
    mode: Literal["scope", "identity"],
) -> None:
    shared_identity = Identity("shared")
    root = Context()
    root.declare({"value": leaf()})
    child = root.fork(scope=root.scope.fork())
    child.dispose()
    with pytest.raises(RuntimeError, match="disposed"):
        child.derive(
            bindings={
                "value": ScopeBinding(
                    (Identity(blocked=mode == "identity"),), blocked=mode == "scope"
                )
            }
        )
    with pytest.raises(RuntimeError, match="disposed"):
        child.derive(bindings={"value": ScopeBinding((shared_identity,), blocked=True)})
    with pytest.raises(RuntimeError, match="disposed"):
        child.derive(bindings={"value": ScopeBinding(blocked=True)})
    root.dispose()

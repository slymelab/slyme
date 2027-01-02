from __future__ import annotations

import asyncio
import gc
import inspect
import weakref
from dataclasses import FrozenInstanceError
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

import slyme.context as context_module
import slyme.context.store as store_module
from slyme.context import (
    Context,
    EntryDef,
    Identity,
    Scope,
    ScopeBinding,
    container,
    leaf,
)
from slyme.context.core import ContextPathError
from slyme.context.store import _Store
from slyme.tree import flatten
from slyme.tree.common import DATA_RULES
from slyme.utils.exception import exception_group


def test_context_exports_declaration_factories_not_the_runtime_store() -> None:
    assert leaf is store_module.leaf
    assert container is store_module.container
    for module in (context_module, store_module):
        assert {"leaf", "container"} <= set(module.__all__)
        assert {"Store", "_Store"}.isdisjoint(module.__all__)
        assert not hasattr(module, "Store")
    assert not hasattr(context_module, "_Store")


def test_string_paths_and_read_only_definitions() -> None:
    ctx = Context()
    remove = ctx.declare({"value": leaf()})
    path = "value"
    definition = ctx.entry_def(path)
    assert isinstance(definition, EntryDef)
    assert ctx.entry_defs[path] is definition
    ctx.set(path, 1)
    assert ctx.get(path) == 1
    remove()
    assert not definition.alive
    with pytest.raises(ContextPathError):
        ctx.get(path)
    ctx.dispose()


def test_registered_functions_remain_data_without_dynamic_attribute_binding() -> None:
    root = Context()
    root.declare(
        {
            "value": leaf(),
            "$": {"methods": {"read_value": leaf(mode="register")}},
        }
    )
    path = "$.methods.read_value"
    value = "value"
    root.set(value, 1)
    child = root.derive()
    child.set(value, 2)

    def read(caller, offset=0):
        return caller.get(value) + offset

    try:
        remove = root.register(path, read)
        assert child.get(path) is read
        assert child.get(path)(child, 10) == 12
        assert root.get(path)(root, 10) == 11
        assert not hasattr(child, "read_value")
        assert not hasattr(root, "install")
        remove_shadow = child.register(path, lambda caller: caller.get(value) * 5)
        assert child.get(path)(child) == 10
        remove_shadow()
        assert child.get(path) is read
        remove()
        assert not child.exists(path)
    finally:
        root.dispose()


R = {
    "a": {
        "b": {"c": leaf(), "d": leaf()},
        "first": leaf(),
        "from_nearest": leaf(),
        "from_oldest": leaf(),
        "keep": leaf(),
        "left": leaf(),
        "new": leaf(),
        "old": leaf(),
        "regular": leaf(),
        "root": leaf(),
        "second": leaf(),
        "temporary": leaf(),
    },
    "absent": leaf(),
    "added": leaf(),
    "age": leaf(),
    "application": {"input": leaf()},
    "blocked": {"child": leaf()},
    "branch": {
        "added": leaf(),
        "marker": leaf(),
        "value": leaf(),
    },
    "c": leaf(),
    "changed": leaf(),
    "group": {
        "child": leaf(),
        "initial": leaf(),
        "later": leaf(),
        "local": leaf(),
        "parent": leaf(),
    },
    "long": leaf(),
    "missing": leaf(),
    "name": leaf(),
    "nested": {"x": leaf()},
    "not_present": leaf(),
    "other": leaf(),
    "payload": leaf(),
    "parent": {"child": leaf()},
    "point": {"label": leaf(), "x": leaf(), "y": leaf()},
    "removed": leaf(),
    "same": leaf(),
    "runtime": {"value": leaf()},
    "service": leaf(mode="register"),
    "settings": leaf(),
    "short": leaf(),
    "user": {"age": leaf(), "name": leaf(), "unknown": leaf()},
    "value": leaf(),
}


def test_paths_with_empty_segments_are_rejected() -> None:
    ctx = Context()
    with pytest.raises(ValueError, match="Invalid Context path"):
        ctx.entry_def("input..value")
    ctx.dispose()


def test_store_entry_looks_up_leaves_and_containers() -> None:
    store = _Store()
    store.declare(
        {
            "input": {
                "": container(),
                "articles": leaf(),
                "count": leaf(),
            },
            "args": leaf(),
        }
    )

    entries = store.entry_defs
    assert store.entry_def("input", role="container") is entries["input"]
    for path in ("input.articles", "input.count", "args"):
        assert store.entry_def(path, role="leaf") is entries[path]
    with pytest.raises(KeyError, match=r"input\.artcles"):
        store._entry("input.artcles")
    with pytest.raises(KeyError, match=r"args\.child"):
        store._entry("args.child")
    assert store.entry_def("", role="container") is entries[""]


def test_store_snapshots_input_and_has_no_attribute_path_api() -> None:
    declaration: dict[str, Any] = {"input": {"value": leaf()}}
    store = _Store()
    store.declare(declaration=declaration)
    declaration["late"] = leaf()

    assert store.entry_def("input.value").alive
    with pytest.raises(KeyError, match="late"):
        store._entry("late")
    with pytest.raises(AttributeError):
        store.input  # type: ignore[attr-defined]


def test_store_declaration_validation() -> None:
    assert not hasattr(context_module, "R")
    assert not hasattr(context_module, "Refs")
    assert _Store().entry_def("", role="container").alive
    with pytest.raises(ValueError, match="without dots"):
        _Store().declare({"bad.path": leaf()})
    with pytest.raises(TypeError, match=r"empty key.*container\(\)"):
        _Store().declare({"bad": {"": {}}})
    with pytest.raises(TypeError, match=r"empty key.*container\(\)"):
        _Store().declare({"bad": {"": leaf()}})
    with pytest.raises(TypeError, match=r"dict or leaf\(\)"):
        _Store().declare({"bad": container()})

    cyclic: dict[str, Any] = {}
    cyclic["again"] = cyclic
    with pytest.raises(RecursionError):
        _Store().declare({"cycle": cyclic})

    names = _Store()
    names.declare(
        {
            "declare": leaf(),
            "from_refs": leaf(),
            "class": leaf(),
            "_private": leaf(),
            "hyphen-name": leaf(),
        }
    )
    entries = names.entry_defs
    for path in ("declare", "from_refs", "class", "_private", "hyphen-name"):
        assert names.entry_def(path) is entries[path]


def test_store_declare_has_independent_disposers_and_rolls_back_conflicts() -> None:
    base = _Store()
    base.declare(
        {
            "input": {
                "": container(),
                "a": leaf(),
            },
            "keep": leaf(),
        }
    )
    extension = {
        "input": {"b": leaf()},
        "output": {"result": leaf()},
    }

    remove_extension = base.declare(extension)
    entries = base.entry_defs
    for path in ("input", "input.a", "input.b", "output.result"):
        assert base.entry_def(path) is entries[path]

    remove_duplicate = base.declare(extension)

    remove_extension()
    assert base.entry_def("input.b") is entries["input.b"]
    remove_duplicate()
    with pytest.raises(KeyError, match="input"):
        base.entry_def("input.b")
    with pytest.raises(KeyError, match="output"):
        base.entry_def("output.result")
    assert base.entry_def("input.a") is entries["input.a"]

    with pytest.raises(ValueError, match="Conflicting path configurations"):
        base.declare(
            {
                "partial": leaf(),
                "input": {"a": leaf(mode="register")},
            }
        )
    assert base.entry_def("input.a") is entries["input.a"]
    with pytest.raises(KeyError, match="partial"):
        base.entry_def("partial")

    leaf_store = _Store()
    leaf_store.declare({"entry": leaf()})
    container_store = _Store()
    container_store.declare({"entry": {"child": leaf()}})
    empty_container = _Store()
    empty_container.declare({"entry": {}})
    assert empty_container.entry_def("entry").alive
    with pytest.raises(ValueError, match="LeafConfig.*ContainerConfig"):
        leaf_store.declare({"entry": {"child": leaf()}})
    with pytest.raises(ValueError, match="LeafConfig.*ContainerConfig"):
        leaf_store.declare({"entry": {}})
    with pytest.raises(ValueError, match="ContainerConfig.*LeafConfig"):
        container_store.declare({"entry": leaf()})
    remove_child = empty_container.declare({"entry": {"child": leaf()}})
    assert empty_container.entry_def("entry.child").alive
    remove_child()
    assert empty_container.entry_def("entry").alive
    with pytest.raises(KeyError, match="child"):
        empty_container.entry_def("entry.child")

    implicit = _Store()
    implicit.declare({"group": {"left": leaf()}})
    explicit = {
        "group": {
            "": container(),
            "right": leaf(),
        }
    }
    remove_explicit = implicit.declare(explicit)
    assert implicit.entry_def("group").alive
    assert implicit.entry_def("group.left").alive
    assert implicit.entry_def("group.right").alive
    remove_explicit()
    with pytest.raises(KeyError, match="right"):
        implicit.entry_def("group.right")

    with pytest.raises(ValueError, match="Conflicting path configurations"):
        base.declare({"keep": leaf(mode="register")})


def test_store_declarations_keep_shared_ancestors_until_the_last_owner() -> None:
    store = _Store()
    remove_left = store.declare({"group": {"left": leaf()}})
    remove_right = store.declare({"group": {"right": leaf()}})

    remove_left()
    with pytest.raises(KeyError, match="left"):
        store._entry("group.left")
    assert store.entry_def("group.right").alive
    assert store.entry_def("group").alive

    remove_right()
    with pytest.raises(KeyError, match="group"):
        store._entry("group")


def test_store_path_can_be_redeclared_with_a_new_structure_after_disposal() -> None:
    declaration = _Store()
    remove_leaf = declaration.declare({"entry": leaf()})
    remove_leaf()

    remove_container = declaration.declare({"entry": {"child": leaf()}})
    assert declaration.entry_def("entry.child").alive
    remove_container()
    with pytest.raises(KeyError, match="entry"):
        declaration._entry("entry")


@pytest.mark.parametrize("reverse", [False, True])
def test_store_claims_release_definitions_in_child_first_order(reverse) -> None:
    store = _Store()
    declaration = {"group": {"value": leaf()}}
    first = store.declare(declaration)
    parent = store._entry("group").definition._declarations
    leaf_claims = store._entry("group.value").definition._declarations
    second = store.declare(declaration)
    assert store._entry("group").definition._declarations is parent
    assert store._entry("group.value").definition._declarations is leaf_claims
    assert len(parent) == len(leaf_claims) == 2
    assert parent.keys() == leaf_claims.keys()

    early, last = (second, first) if reverse else (first, second)
    early()
    assert len(parent) == len(leaf_claims) == 1
    assert store.entry_def("group.value").alive
    last()
    assert not parent and not leaf_claims

    remove_new = store.declare({"group": leaf()})
    current = store._entry("group").definition._declarations
    assert current is not parent
    assert len(current) == 1
    assert store.entry_def("group").alive
    remove_new()


def test_released_declaration_disposer_and_definition_do_not_keep_store_alive():
    ctx = Context()
    remove = ctx.declare({"value": leaf()})
    entry = ctx.entry_def("value")
    store_ref = weakref.ref(ctx._store)
    remove()
    ctx.dispose()
    del ctx
    gc.collect()
    assert store_ref() is None
    assert not entry.alive
    remove()


@pytest.mark.parametrize("failure_path", ["group", "group.value", "group.nested.value"])
def test_failed_declaration_registration_rolls_back_only_its_claims(
    monkeypatch: pytest.MonkeyPatch, failure_path: str
) -> None:
    declaration = _Store()
    declaration.declare({"stable": leaf()})
    original = EntryDef._declare
    stable = declaration._entry("stable").definition._declarations
    original_claims = stable.copy()
    root = declaration._entry("")
    root_claims = root.definition._declarations.copy()

    contributions = {
        "group": container(),
        "group.value": leaf(),
        "group.nested.value": leaf(),
    }

    def fail(self, declaration_id, config):
        if config is contributions[failure_path]:
            raise ValueError("registration failed")
        original(self, declaration_id, config)

    with monkeypatch.context() as patch:
        patch.setattr(EntryDef, "_declare", fail)
        with pytest.raises(ValueError, match="registration failed") as caught:
            declaration.declare(
                {
                    "stable": leaf(),
                    "temporary": leaf(),
                    "group": {
                        "": contributions["group"],
                        "value": contributions["group.value"],
                        "nested": {"value": contributions["group.nested.value"]},
                    },
                }
            )
        caught.match(f"Context path {failure_path!r}")
    assert tuple(declaration._entries[""].children) == ("stable",)
    assert declaration._entry("stable").definition._declarations is stable
    assert stable == original_claims
    assert declaration._entry("") is root
    assert root.definition._declarations == root_claims
    for path in ("temporary", "group", "group.value", "group.nested.value"):
        with pytest.raises(KeyError):
            declaration._entry(path)
    remove = declaration.declare({"group": {"value": leaf()}})
    remove()
    assert tuple(declaration._entries[""].children) == ("stable",)


@pytest.mark.parametrize(
    "failures",
    [
        [ValueError("right failed")],
        [ValueError("right failed"), RuntimeError("left failed")],
        [asyncio.CancelledError("right cancelled"), ValueError("left failed")],
    ],
)
def test_store_disposal_collects_failures_and_replays_without_repeating(
    monkeypatch, failures: list[BaseException]
) -> None:
    ctx = Context()
    initial = ctx.entry_defs
    remove = ctx.declare({"left": leaf(), "middle": leaf(), "right": leaf()})
    left = ctx.entry_def("left")
    right = ctx.entry_def("right")
    original = _Store._delete_entry
    calls = []
    by_path = dict(zip(("right", "left"), failures, strict=False))

    def cleanup(self, path):
        calls.append(path)
        original(self, path)
        if path in by_path:
            raise by_path[path]

    with monkeypatch.context() as patch:
        patch.setattr(_Store, "_delete_entry", cleanup)
        first_error = None
        for _ in range(2):
            with pytest.raises(type(exception_group("expected", failures))) as caught:
                remove()
            assert caught.value.exceptions == tuple(failures)
            if first_error is None:
                first_error = caught.value
            else:
                assert caught.value is first_error
    assert calls == ["right", "middle", "left"]
    assert not left.alive and not right.alive
    assert ctx.entry_defs == initial
    ctx.dispose()


def test_store_rollback_cleanup_failure_preserves_registration_error(monkeypatch):
    store = _Store()
    store.declare({"stable": leaf()})
    cleanup_failure = RuntimeError("rollback failed")
    original = _Store._delete_entry

    def cleanup(self, path):
        original(self, path)
        raise cleanup_failure

    monkeypatch.setattr(_Store, "_delete_entry", cleanup)
    with pytest.raises(type(exception_group("expected", [cleanup_failure]))) as caught:
        store.declare({"temporary": leaf(), "stable": leaf(mode="register")})

    assert caught.value.exceptions == (cleanup_failure,)
    assert isinstance(caught.value.__context__, ValueError)
    assert "Conflicting path configurations" in str(caught.value.__context__)
    assert caught.value.__cause__ is None
    assert tuple(store._entries[""].children) == ("stable",)
    assert len(store._entry("stable").definition._declarations) == 1
    assert len(store._entry("").definition._declarations) == 2


def test_store_disposal_prevents_old_context_values_from_reappearing() -> None:
    root = Context()
    remove_old = root.declare({"plugin": {"value": leaf(mode="register")}})
    left = root.fork(scope=root.scope.fork())
    right = root.fork(scope=root.scope.fork())
    old_path = "plugin.value"
    left.register(old_path, "left-old")
    right.register(old_path, "right-old")
    remove_old()
    with pytest.raises(ContextPathError, match="plugin.value"):
        left.get(old_path)
    remove_new = root.declare({"plugin": {"value": leaf()}})
    assert not left.exists(old_path)
    assert not right.exists(old_path)
    left.set(old_path, "left-new")
    assert left.get(old_path) == "left-new"
    assert not right.exists(old_path)
    remove_new()
    root.dispose()


def test_context_view_tracks_the_live_declaration_path() -> None:
    ctx = Context()
    remove_old = ctx.declare({"plugin": {"value": leaf()}})
    ctx.set("plugin.value", "old")
    view = ctx.get("plugin")

    remove_old()
    with pytest.raises(ContextPathError, match="plugin"):
        view.get("value")
    with pytest.raises(ContextPathError, match="plugin"):
        view.flatten()

    remove_new = ctx.declare({"plugin": {"value": leaf()}})
    assert view.get("value", "missing") == "missing"
    ctx.set("plugin.value", "new")
    assert view.to_dict() == {"value": "new"}
    remove_new()


def test_declarations_go_into_the_root_store() -> None:
    core = {"plugin": {"base": leaf()}}
    extension = {"plugin": {"extra": leaf()}}
    plugin_path = "plugin.extra"
    root = Context()
    root.declare(core)
    child = root.fork()

    assert child._store is root._store
    with pytest.raises(KeyError):
        child.entry_def("plugin.extra")
    remove_extension = root.declare(extension)

    child.set(plugin_path, 1)
    assert child.get("plugin.extra") == 1
    remove_local = child.declare({"context_only": leaf()})
    root.set("context_only", 2)
    assert child.get("context_only") == 2
    remove_local()
    with pytest.raises(ContextPathError):
        child.get("context_only")
    remove_extension()
    with pytest.raises(KeyError):
        child.entry_def("plugin.extra")
    root.dispose()


def test_context_requires_declared_keys_and_inherits_its_parent_declaration() -> None:
    root = Context()
    root.declare(R)

    for operation in (
        lambda: root.get("unknown.path", None),
        lambda: root.exists("unknown.path"),
        lambda: root.set("unknown.path", 1),
        lambda: root.delete("unknown.path"),
    ):
        with pytest.raises(ContextPathError, match="unknown"):
            operation()

    root.set("value", 1)
    assert root.get("value") == 1
    assert root.flatten() == {**root.get("$").flatten(), "value": 1}

    unrelated = Context()
    unrelated.declare(R)
    assert unrelated.root is unrelated
    assert unrelated._store is not root._store
    assert not unrelated.exists("value")
    child = root.fork()
    assert child._store is root._store
    root.dispose()
    unrelated.dispose()


def test_context_operations_respect_declaration_leaf_and_container_roles() -> None:
    declaration = {
        "leaf": leaf(),
        "container": {"child": leaf()},
        "custom_container": {
            "": container(),
            "child": leaf(),
        },
    }
    ctx = Context()
    ctx.declare(declaration)

    with pytest.raises(ContextPathError, match="container.*not a leaf"):
        ctx.set("container", 1)
    with pytest.raises(ContextPathError, match="container.*not a leaf"):
        ctx.register("container", 1)
    with pytest.raises(ContextPathError, match="custom_container.*not a leaf"):
        ctx.set("custom_container", 1)
    with pytest.raises(ContextPathError, match="leaf.*not a container"):
        tuple(ctx.keys("leaf"))
    with pytest.raises(ContextPathError, match="leaf.*not a container"):
        ctx.to_dict("leaf")

    with pytest.raises(ContextPathError, match="container.*not a leaf"):
        ctx.bind("container", None)
    assert not ctx.exists("leaf")

    ctx.set("leaf", {"child": 1})
    ctx.set("container.child", 2)
    ctx.set("custom_container.child", 3)

    assert ctx.get("leaf") == {"child": 1}
    assert ctx.to_dict("container") == {"child": 2}
    assert ctx.to_dict("custom_container") == {"child": 3}


def test_context_crud_views_and_user_dict_leaves() -> None:
    settings = {"theme": "dark"}
    ctx = Context()
    ctx.declare(
        {
            "user": R["user"],
            "settings": R["settings"],
            "missing": R["missing"],
            "not_present": R["not_present"],
        }
    )
    ctx.set("user.name", "Ada")
    ctx.set("user.age", 37)
    ctx.set("settings", settings)

    assert ctx.get("user.name") == "Ada"
    assert ctx.get("missing", "fallback") == "fallback"
    assert ctx.exists("user.age")
    assert not ctx.exists("user.unknown")
    assert set(ctx.keys()) == {"$", "user", "settings"}
    assert set(ctx.keys("user")) == {"name", "age"}
    assert ctx.to_dict() == {
        "$": ctx.get("$").to_dict(),
        "user": {"name": "Ada", "age": 37},
        "settings": {"theme": "dark"},
    }

    user = ctx.get("user")
    assert user.to_dict() == {"name": "Ada", "age": 37}
    assert user.get("name") == "Ada"
    assert user.exists("age")
    assert set(user.keys()) == {"name", "age"}
    assert ctx.flatten() == {
        **ctx.get("$").flatten(),
        "user.name": "Ada",
        "user.age": 37,
        "settings": settings,
    }
    assert user.flatten() == {
        "user.name": "Ada",
        "user.age": 37,
    }

    ctx.delete("user.age")
    assert not ctx.exists("user.age")
    ctx.delete("user.name")
    assert ctx.exists("user")
    assert user.to_dict() == {}
    ctx.delete("settings")
    ctx.delete("not_present")
    assert ctx.to_dict() == {"$": ctx.get("$").to_dict(), "user": {}}


def test_context_creation_is_separate_from_declaration_and_assignment() -> None:
    parameters = {
        name: parameter
        for name, parameter in inspect.signature(Context).parameters.items()
        if not name.startswith("_")
    }
    assert tuple(parameters) == (
        "parent",
        "scope",
        "bindings",
        "dispose_mode",
        "facet_factory",
    )
    assert all(p.kind is inspect.Parameter.KEYWORD_ONLY for p in parameters.values())
    assert parameters["parent"].default is parameters["scope"].default is None
    assert parameters["bindings"].default is None
    assert parameters["dispose_mode"].default == "sequential"
    assert parameters["facet_factory"].default is None
    ctx = Context()
    assert ctx.to_dict() == {
        "$": ctx.get("$").to_dict(),
    }
    assert list(ctx.entry_defs) == [
        "",
        "$",
        "$.tree",
        "$.tree.data",
        "$.tree.data.rules",
        "$.eval",
        "$.eval.handlers",
        "$.inspection",
        "$.inspection.tree_rules",
    ]
    with pytest.raises(ContextPathError, match="value"):
        ctx.set("value", 1)
    ctx.declare({"value": leaf()})
    ctx.set("value", 1)
    assert ctx.get("value") == 1
    ctx.dispose()


def test_context_constructor_accepts_keyword_ownership_and_visibility() -> None:
    root = Context()
    root.declare({"a": R["a"], "c": R["c"]})
    root.set("a.b.c", 1)
    child_scope = root.scope.fork()
    child = Context(parent=root, scope=child_scope)
    child.set("c", 3)

    assert child.parent is root
    assert child.scope is child_scope
    assert root.root is root
    assert child.root is root
    assert vars(root)["root"] is root
    assert vars(child)["root"] is root
    assert "_root" not in vars(child)
    with pytest.raises(FrozenInstanceError):
        child.root = child
    assert child.to_dict() == {
        "$": child.get("$").to_dict(),
        "c": 3,
        "a": {"b": {"c": 1}},
    }
    assert child.to_dict(local=True) == {
        "$": root.get("$").to_dict(),
        "a": {"b": {}},
        "c": 3,
    }

    root.dispose()


def test_context_path_errors_do_not_partially_mutate() -> None:
    ctx = Context()
    ctx.declare(
        {
            "blocked": R["blocked"],
            "parent": R["parent"],
            "short": R["short"],
            "absent": R["absent"],
        }
    )
    ctx.set("blocked.child", 1)

    with pytest.raises(ContextPathError, match="blocked.*not a leaf"):
        ctx.set("blocked", 2)
    assert ctx.to_dict() == {
        "$": ctx.get("$").to_dict(),
        "blocked": {"child": 1},
        "parent": {},
    }

    with pytest.raises(ContextPathError, match="parent.*not a leaf"):
        ctx.set("parent", 1)
    assert ctx.to_dict() == {
        "$": ctx.get("$").to_dict(),
        "blocked": {"child": 1},
        "parent": {},
    }

    ctx.set("short", 3)
    with pytest.raises(ContextPathError, match="short.*not a container"):
        list(ctx.keys("short"))
    with pytest.raises(ContextPathError, match="short.*not a container"):
        ctx.to_dict("short")
    with pytest.raises(ContextPathError):
        ctx.get("absent")


def test_context_delete_and_set_are_separate_operations() -> None:
    ctx = Context()
    ctx.declare({"a": R["a"], "other": R["other"]})
    ctx.set("a.old", 1)
    ctx.set("a.keep", 2)
    ctx.set("other", 3)

    ctx.delete("a")
    ctx.set("a.new", 4)
    assert ctx.to_dict() == {
        "$": ctx.get("$").to_dict(),
        "a": {"b": {}, "new": 4},
        "other": 3,
    }

    ctx.delete("a")
    ctx.delete("a.new")
    ctx.set("other", 5)
    assert ctx.to_dict() == {"$": ctx.get("$").to_dict(), "a": {"b": {}}, "other": 5}


def test_context_deletion_does_not_change_declaration_structure_roles() -> None:
    ctx = Context()
    ctx.declare({"a": R["a"], "settings": R["settings"]})
    ctx.set("a.b.c", 1)

    with pytest.raises(ContextPathError, match="a.*not a leaf"):
        ctx.set("a", 2)
    assert ctx.to_dict() == {"$": ctx.get("$").to_dict(), "a": {"b": {"c": 1}}}

    ctx.delete("a")
    assert ctx.exists("a")
    assert ctx.to_dict("a") == {"b": {}}
    with pytest.raises(ContextPathError, match="a.*not a leaf"):
        ctx.set("a", 5)
    ctx.set("a.b.d", 6)
    assert ctx.to_dict() == {"$": ctx.get("$").to_dict(), "a": {"b": {"d": 6}}}

    ctx.set("settings", {"theme": "dark"})
    ctx.delete("settings")
    with pytest.raises(ContextPathError, match="settings.*not a container"):
        ctx.to_dict("settings")


def test_context_mutation_validates_before_inplace_apply() -> None:
    ctx = Context()
    ctx.declare({"a": R["a"], "blocked": R["blocked"], "other": R["other"]})
    ctx.set("a.b.c", 1)
    ctx.set("blocked.child", 2)
    ctx.set("other", 3)
    with pytest.raises(ContextPathError, match="blocked.*not a leaf"):
        ctx.set("blocked", 5)
    assert ctx.to_dict() == {
        "$": ctx.get("$").to_dict(),
        "a": {"b": {"c": 1}},
        "blocked": {"child": 2},
        "other": 3,
    }

    ctx.set("a.b.c", 6)
    ctx.set("a.new", 7)
    assert ctx.to_dict("a") == {"b": {"c": 6}, "new": 7}


@given(
    st.recursive(
        st.integers() | st.text(max_size=20) | st.none(),
        lambda children: (
            st.lists(children, max_size=4)
            | st.tuples(children, children)
            | st.dictionaries(st.text(min_size=1, max_size=6), children, max_size=4)
        ),
        max_leaves=20,
    )
)
def test_context_eval_engine_flatten_round_trip(tree: Any) -> None:
    leaves, definition = flatten(tree, rules=DATA_RULES)
    assert definition.unflatten(leaves) == tree


def test_context_is_an_opaque_tree_leaf() -> None:
    ctx = Context()
    ctx.declare(R)
    ctx.set("a.b.c", 1)
    ctx.set("c", 2)

    leaves, definition = flatten(ctx, rules=DATA_RULES)
    rebuilt = definition.unflatten(leaves)
    assert rebuilt is ctx


def test_flatten_reconstructs_context_without_copying_leaf_values() -> None:
    shared_mapping = {"items": [1, 2]}
    shared_marker = object()
    ctx = Context()
    ctx.declare(R)
    ctx.set("branch.value", shared_mapping)
    ctx.set("branch.marker", shared_marker)
    ctx.set("other", shared_mapping)

    flattened = {
        path: value
        for path, value in ctx.flatten().items()
        if not path.startswith("$.")
    }
    rebuilt = Context()
    rebuilt.declare(R)
    for path, value in flattened.items():
        rebuilt.set(path, value)

    assert flattened == {
        "branch.value": shared_mapping,
        "branch.marker": shared_marker,
        "other": shared_mapping,
    }
    assert rebuilt.get("branch.value") is shared_mapping
    assert rebuilt.get("branch.marker") is shared_marker
    assert rebuilt.get("other") is shared_mapping

    rebuilt.set("branch.added", "rebuilt-only")
    rebuilt.delete("branch.marker")
    assert not ctx.exists("branch.added")
    assert ctx.exists("branch.marker")

    shared_mapping["items"].append(3)
    assert rebuilt.get("branch.value")["items"] == [1, 2, 3]
    assert ctx.get("branch.value")["items"] == [1, 2, 3]

    assert ctx.get("branch").flatten() == {
        "branch.value": shared_mapping,
        "branch.marker": shared_marker,
    }


def test_to_dict_is_a_nested_projection_while_flatten_preserves_leaf_paths() -> None:
    leaf_declaration = {"settings": leaf()}
    tree_declaration = {"settings": {"theme": leaf()}}
    mapping_leaf = Context()
    mapping_leaf.declare(leaf_declaration)
    mapping_leaf.set("settings", {"theme": "dark"})
    structured = Context()
    structured.declare(tree_declaration)
    structured.set("settings.theme", "dark")

    assert mapping_leaf.get("settings") == structured.to_dict("settings")
    assert mapping_leaf.flatten() == {
        **mapping_leaf.get("$").flatten(),
        "settings": {"theme": "dark"},
    }
    assert structured.flatten() == {
        **structured.get("$").flatten(),
        "settings.theme": "dark",
    }


def test_context_fork_shares_its_scope_by_default() -> None:
    value = "runtime.value"
    root = Context()
    root.declare(R)
    child = root.fork()
    sibling = root.fork()

    assert child.parent is root
    assert sibling.parent is root
    assert child.scope is root.scope
    assert sibling.scope is root.scope

    root.set(value, 1)
    assert child.get(value, local=True) == 1

    child.set(value, 2)
    assert root.get(value) == 2
    assert sibling.get(value) == 2
    sibling.delete(value)
    assert not root.exists(value)
    assert not child.exists(value)


def test_context_explicit_child_scope_has_live_inheritance_and_local_writes() -> None:
    value = "runtime.value"
    root = Context()
    root.declare(R)
    child = root.fork(scope=root.scope.fork())
    sibling = root.fork(scope=root.scope.fork())

    root.set(value, 1)
    assert child.get(value) == 1
    assert not child.exists(value, local=True)

    child.set(value, 2)
    assert child.get(value) == 2
    assert child.get(value, local=True) == 2
    assert root.get(value) == 1
    assert sibling.get(value) == 1

    root.set(value, 3)
    assert child.get(value) == 2
    assert sibling.get(value) == 3
    child.delete(value)
    assert child.get(value) == 3
    assert "data" not in vars(child)
    assert not hasattr(child, "parent_contexts")


def test_context_lifecycle_parent_and_scope_visibility_are_orthogonal() -> None:
    value = "value"
    root = Context()
    root.declare(R)
    left_scope = root.scope.fork(label="left")
    right_scope = root.scope.fork(label="right")
    left = root.fork(scope=left_scope)
    right = root.fork(scope=right_scope)

    left.set(value, "left")
    right.set(value, "right")
    assert left.get(value) == "left"
    assert right.get(value) == "right"

    combined_scope = Scope(label="combined", parent=left_scope)
    combined = right.fork(scope=combined_scope)
    assert combined.parent is right
    assert combined.get(value) == "left"


def test_independent_context_roots_do_not_share_data_through_a_scope() -> None:
    value = "value"
    shared_scope = Scope(label="shared")
    left = Context(scope=shared_scope)
    left.declare(R)
    right = Context(scope=shared_scope)
    right.declare(R)

    left.set(value, 1)

    assert left.scope is right.scope
    assert right.get(value, "missing") == "missing"


def test_context_crud_uses_only_the_bound_scope() -> None:
    operations = (
        Context.get,
        Context.exists,
        Context.keys,
        Context.to_dict,
        Context.flatten,
        Context.bind,
        Context.set,
        Context.register,
        Context.entry_def,
        Context.delete,
    )

    for operation in operations:
        assert "scope" not in inspect.signature(operation).parameters
    assert tuple(inspect.signature(Context.bind).parameters) == (
        "self",
        "path",
        "binding",
    )
    assert "scope" in inspect.signature(Context.fork).parameters


def test_context_bind_shares_only_the_selected_leaf() -> None:
    root = Context()
    root.declare(R)
    identity = Identity(blocked=True)
    left = root.derive(bindings={"value": ScopeBinding((identity,), blocked=False)})
    right = root.derive(bindings={"value": ScopeBinding((identity,), blocked=False)})
    left.set("value", "shared")
    left.set("runtime.value", "left-only")

    assert right.get("value", local=True) == "shared"
    assert not right.exists("runtime.value", local=True)
    right.delete("value")
    assert not left.exists("value", local=True)
    root.dispose()


def test_context_read_operations_can_select_local_or_effective_data() -> None:
    root = Context()
    root.declare({"group": R["group"]})
    root.set("group.parent", 1)
    child = root.fork(scope=root.scope.fork())
    child.set("group.child", 2)

    assert tuple(child.keys("group")) == ("child", "parent")
    assert tuple(child.keys("group", local=True)) == ("child",)
    assert child.to_dict() == {
        "$": child.get("$").to_dict(),
        "group": {"child": 2, "parent": 1},
    }
    assert child.to_dict(local=True) == {
        "$": root.get("$").to_dict(),
        "group": {"child": 2},
    }
    assert child.flatten() == {
        **child.get("$").flatten(),
        "group.child": 2,
        "group.parent": 1,
    }
    assert child.flatten(local=True) == {
        **root.get("$").flatten(),
        "group.child": 2,
    }
    assert child.get("group.child", local=True) == 2


def test_context_views_follow_later_parent_and_child_changes() -> None:
    root = Context()
    root.declare(R)
    root.set("group.initial", 1)
    child = root.fork(scope=root.scope.fork())
    view = child.get("group")

    root.set("group.later", 2)
    child.set("group.local", 3)
    assert view.to_dict() == {
        "local": 3,
        "initial": 1,
        "later": 2,
    }

    child.delete("group.local")
    root.delete("group.initial")
    root.delete("group.later")
    assert view.to_dict() == {}


def test_context_structural_lookup_merges_declared_container_branches() -> None:
    root = Context()
    root.declare(R)
    root.set("a.b.c", 1)

    child = root.fork(scope=root.scope.fork())
    child.set("a.b.d", 2)
    assert child.to_dict("a.b") == {"d": 2, "c": 1}

    root.set("a.from_oldest", True)
    child.set("a.from_nearest", True)
    assert child.to_dict("a") == {
        "b": {"d": 2, "c": 1},
        "from_nearest": True,
        "from_oldest": True,
    }

    child.set("a.b.c", 3)
    assert child.to_dict("a.b") == {"d": 2, "c": 3}


def test_context_views_follow_declaration_structure_and_declaration_order() -> None:
    declaration = {
        "group": {
            "first": leaf(),
            "nested": {"value": leaf()},
            "empty": {"value": leaf()},
        }
    }
    ctx = Context()
    ctx.declare(declaration)
    ctx.set("group.nested.value", 2)
    ctx.set("group.first", 1)
    view = ctx.get("group")

    assert tuple(ctx.keys("group")) == ("first", "nested", "empty")
    assert tuple(view.keys()) == ("first", "nested", "empty")
    assert list(ctx.to_dict("group")) == ["first", "nested", "empty"]
    assert ctx.exists("group.empty")
    assert view.to_dict("empty") == {}

    ctx.declare({"group": {"later": leaf()}})
    ctx.set("group.later", 3)
    assert tuple(view.keys()) == ("first", "nested", "empty", "later")


def test_explicit_identity_routes_merge_container_leaves() -> None:
    root = Context()
    root.declare(R)
    root.set("a.root", 1)
    left_id, right_id = Identity(), Identity()
    left = root.derive(bindings={"a.left": left_id})
    right = root.derive(bindings={"a.root": right_id})
    left.set("a.left", 2)
    right.set("a.root", 3)
    child = root.derive(
        bindings={
            "a.left": ScopeBinding((Identity(), left_id)),
            "a.root": ScopeBinding((Identity(), right_id)),
        }
    )
    assert child.to_dict("a") == {"b": {}, "left": 2, "root": 3}
    root.dispose()


def test_context_registration_shadows_inheritance_and_is_exactly_reversible() -> None:
    value = "service"
    root = Context()
    root.declare(R)
    remove_root = root.register(value, "root")

    with pytest.raises(ContextPathError, match="existing local"):
        root.register(value, "other")
    with pytest.raises(ContextPathError, match="register"):
        root.set(value, "other")

    child = root.fork(scope=root.scope.fork())
    remove_child = child.register(value, "child")
    assert child.get(value) == "child"
    remove_child()
    remove_child()
    assert child.get(value) == "root"

    remove_root()
    assert not root.exists(value)


def test_context_assignment_paths_reject_registration() -> None:
    value = "value"
    ctx = Context()
    ctx.declare(R)
    with pytest.raises(ContextPathError, match="requires 'register'"):
        ctx.register(value, 1)
    ctx.set(value, 2)

    assert ctx.get(value) == 2


def test_context_barrier_survives_registration_removal() -> None:
    value = "service"
    root = Context()
    root.declare(R)
    root.register(value, "root")

    isolated = root.derive(bindings={value: ScopeBinding(blocked=True)})
    assert isolated.get(value, "missing") == "missing"
    assert not isolated.exists(value)
    assert not isolated.exists(value, local=True)

    remove_local = isolated.register(value, "local")
    assert isolated.get(value) == "local"
    with pytest.raises(ContextPathError, match="register"):
        isolated.set(value, "other")
    remove_local()
    assert isolated.get(value, "missing") == "missing"
    assert root.get(value) == "root"


@pytest.mark.parametrize("mode", ["scope", "identity"])
def test_context_barrier_stops_parent_lookup(mode) -> None:
    value = "value"
    root = Context()
    root.declare(R)
    root.set(value, "root")
    left = root.derive(
        bindings={
            value: ScopeBinding(
                (Identity(blocked=mode == "identity"),), blocked=mode == "scope"
            )
        }
    )
    right = root.fork(scope=root.scope.fork())
    right.set(value, "right")
    child_scope = Scope(parent=left.scope)
    child = left.fork(scope=child_scope)

    assert tuple(child.scope.lineage()) == (
        child_scope,
        left.scope,
        root.scope,
    )
    assert child.get(value, "missing") == "missing"

    child.set(value, "child")
    assert child.get(value) == "child"
    child.delete(value)
    assert child.get(value, "missing") == "missing"


@pytest.mark.parametrize("binding", [ScopeBinding(), ScopeBinding(blocked=True)])
def test_context_derive_bindings_require_declared_leaves(binding: ScopeBinding) -> None:
    ctx = Context()
    ctx.declare(R)

    with pytest.raises(ContextPathError, match="container.*not a leaf"):
        ctx.derive(bindings={"group": binding})


def test_context_register_disposer_preserves_declared_containers() -> None:
    ctx = Context()
    ctx.declare({"a": {"b": {"c": leaf(mode="register")}}})

    remove = ctx.register("a.b.c", "temporary")
    assert ctx.get("a.b.c") == "temporary"
    remove()

    assert ctx.exists("a")
    assert ctx.exists("a.b", local=True)
    assert not ctx.exists("a.b.c")
    assert ctx.to_dict("a") == {"b": {}}


def test_context_registration_withdrawals_leave_an_empty_container() -> None:
    ctx = Context()
    ctx.declare({"a": {name: leaf(mode="register") for name in ("first", "second")}})

    remove_first = ctx.register("a.first", 1)
    remove_second = ctx.register("a.second", 2)
    remove_first()
    assert ctx.to_dict("a") == {"second": 2}
    remove_second()

    assert ctx.exists("a")
    assert ctx.to_dict("a") == {}


def test_repeated_withdrawal_preserves_an_empty_container() -> None:
    ctx = Context()
    ctx.declare({"a": {name: leaf(mode="register") for name in ("old", "new")}})

    stale_disposer = ctx.register("a.old", 1)
    stale_disposer()
    assert ctx.exists("a")
    assert ctx.to_dict("a") == {}

    remove_new = ctx.register("a.new", 2)
    remove_new()
    assert ctx.exists("a")
    assert ctx.to_dict("a") == {}
    stale_disposer()


def test_context_register_disposer_does_not_retain_removed_payload() -> None:
    class Payload:
        pass

    ctx = Context()
    ctx.declare({"payload": leaf(mode="register")})
    payload = Payload()
    payload_ref = weakref.ref(payload)
    dispose = ctx.register("payload", payload)

    dispose()
    del payload
    gc.collect()

    assert payload_ref() is None
    dispose()


def test_context_parent_retains_children_until_explicit_disposal() -> None:
    class Payload:
        pass

    value = "payload"
    root = Context()
    root.declare(R)
    child = root.fork(scope=root.scope.fork())
    payload = Payload()
    child_ref = weakref.ref(child)
    payload_ref = weakref.ref(payload)
    child.set(value, payload)

    del child
    del payload
    gc.collect()

    retained_child = child_ref()
    assert retained_child is not None
    assert payload_ref() is not None
    retained_child.dispose()
    del retained_child
    gc.collect()

    assert child_ref() is None
    assert payload_ref() is None
    assert not root.exists(value)


def test_context_keeps_a_container_after_removing_its_last_local_leaf() -> None:
    root = Context()
    root.declare(
        {
            "a": {
                "root": leaf(),
                "regular": leaf(),
                "temporary": leaf(mode="register"),
            }
        }
    )
    root.set("a.root", "root")
    child = root.fork(scope=root.scope.fork())

    remove = child.register("a.temporary", 1)
    child.set("a.regular", 2)
    child.delete("a.regular")
    remove()

    assert child.to_dict("a") == {"root": "root"}
    assert child.exists("a", local=True)
    assert child.to_dict("a", local=True) == {}


def test_context_keeps_user_mappings_as_atomic_leaves() -> None:
    settings = {"theme": "dark"}
    ctx = Context()
    ctx.declare(R)
    ctx.set("settings", settings)

    assert ctx.get("settings") is settings
    with pytest.raises(ContextPathError, match="theme"):
        ctx.exists("settings.theme")
    assert ctx.flatten() == {**ctx.get("$").flatten(), "settings": settings}


def test_flatten_can_materialize_an_effective_context() -> None:
    value = "value"
    root = Context()
    root.declare(R)
    root.set(value, 1)
    child = root.fork(scope=root.scope.fork())

    snapshot = Context()
    snapshot.declare(R)
    snapshot.set(value, child.get(value))
    assert snapshot.parent is None
    assert snapshot.get(value) == 1

    root.set(value, 2)
    assert child.get(value) == 2
    assert snapshot.get(value) == 1


def test_flatten_cannot_implicitly_recreate_registration_ownership() -> None:
    value = "value"
    declaration = {"value": leaf(mode="register")}
    ctx = Context()
    ctx.declare(declaration)
    dispose = ctx.register(value, 1)

    with pytest.raises(ContextPathError, match="register"):
        context_4 = Context()
        context_4.declare(declaration)
        context_4.set(value, ctx.flatten()[value])
    snapshot = Context()
    snapshot.declare(declaration)
    snapshot.register(value, 2)
    assert snapshot.get(value) == 2
    assert ctx.get(value) == 1
    dispose()

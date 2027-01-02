"""Context accepts trees of declarations and exposes read-only definitions."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Hashable, Iterable, Mapping
from typing import Any, TypeVar

from tests.compose_helpers import ValueLayer, collect_values
from typing_extensions import assert_type

from slyme.context import (
    Compose,
    Config,
    ContainerConfig,
    Context,
    Declaration,
    DeclarationTree,
    EntryDef,
    Identity,
    LeafConfig,
    Metadata,
    ScopeBinding,
    container,
    leaf,
)
from slyme.context.core import ContextView
from slyme.context.store import (
    _ContainerEntry,
    _LeafEntry,
    _ScopedEntry,
    _SharedEntry,
    _Store,
)

_T = TypeVar("_T")


def check_paths(ctx: Context, path: str, entry: EntryDef) -> None:
    assert_type(ctx.get(path), Any)
    assert_type(ctx.get(path, None), Any)
    assert_type(entry.alive, bool)
    assert_type(entry.config, Config)
    ctx.set(path, 1)
    ctx.get(entry)  # type: ignore[arg-type]
    ctx.entry_def(None)  # type: ignore[arg-type]
    entry.config = LeafConfig()  # type: ignore[misc]
    entry.metadata = {}  # type: ignore[misc]
    entry.alive = False  # type: ignore[misc]
    entry.clear()  # type: ignore[attr-defined]


def check_types(ctx: Context, store: _Store, mapping: Mapping[str, Any]) -> None:
    Context(parent=ctx, scope=ctx.scope)
    Context(data={})  # type: ignore[call-overload]
    Context(store=store)  # type: ignore[call-overload]
    assert_type(ctx.entry_defs, Mapping[str, EntryDef])
    assert_type(ctx.entry_defs["value"], EntryDef)
    ctx.entry_defs["value"] = EntryDef()  # type: ignore[index]
    assert_type(ctx.entry_def("value", role="leaf"), EntryDef)
    assert_type(ctx.flatten(), dict[str, Any])
    assert_type(ctx.flatten("group"), dict[str, Any])
    assert_type(ctx.flatten("group", local=True), dict[str, Any])
    identity = Identity("shared", blocked=True)
    values: Compose[ValueLayer[str], tuple[str, ...]] = Compose(
        factory=ValueLayer[str], query=collect_values
    )
    assert_type(ctx.fork(), Context)
    assert_type(ctx.fork(scope=ctx.scope), Context)
    assert_type(ctx.fork(bindings={"value": identity}), Context)
    ctx.derive(scope=ctx.scope)  # type: ignore[call-arg]
    ctx.derive(scope_label="named")  # type: ignore[call-arg]
    ctx.derive(scope_parent=None)  # type: ignore[call-arg]
    assert_type(ctx.derive(bindings={"value": identity}), Context)
    ctx.fork(bindings={values: identity})  # type: ignore[dict-item]
    ctx.derive(bindings={values: identity})  # type: ignore[dict-item]
    assert_type(
        Context(parent=ctx, scope=ctx.scope.fork(), bindings={"value": identity}),
        Context,
    )
    assert_type(ctx.bind("value", identity), None)
    assert_type(ctx.bind("value", iter([identity])), None)
    assert_type(ctx.bind(path="value", binding=ScopeBinding()), None)
    assert_type(ctx.bind("value", None), None)
    ctx.bind(values, identity)  # type: ignore[arg-type]
    ctx.bind("value")  # type: ignore[call-arg]
    assert_type(values.bind(ctx.scope, identity), None)
    assert_type(values.bind(ctx.scope, ScopeBinding()), None)
    assert_type(values.bind(ctx.scope, (identity,)), None)
    assert_type(values.bind(ctx.scope, None), None)
    ctx.bind("value", "invalid")  # type: ignore[arg-type]
    values.bind(ctx.scope, 1)  # type: ignore[arg-type]
    values.bind(ctx.scope)  # type: ignore[call-arg]
    assert_type(store.entry_defs, Mapping[str, EntryDef])
    assert_type(store.entry_def("value"), EntryDef)
    assert_type(store.entry_def("value").metadata, Mapping[str, Metadata])
    assert_type(leaf(), Declaration)
    assert_type(leaf(scoped=False, mode="register"), Declaration)
    assert_type(LeafConfig().scoped, bool)
    leaf(scoped="no")  # type: ignore[arg-type]
    assert_type(container(), Declaration)
    leaf(int)  # type: ignore[misc, arg-type]
    LeafConfig[int]()  # type: ignore[misc]
    marker = Metadata()
    annotated = leaf(metadata={"app.marker": marker})
    assert_type(annotated, Declaration)
    assert_type(annotated.config, Config)
    assert_type(LeafConfig().equals(ContainerConfig()), bool)
    assert_type(annotated.metadata, Mapping[str, Metadata])
    assert_type(marker.equals(marker), bool)
    container(metadata={"app.marker": marker})
    leaf(metadata={"invalid": "text"})  # type: ignore[dict-item]
    config = leaf()
    entry: EntryDef[Config] = EntryDef()
    entry._declare(("plugin", 1), config)
    assert_type(entry.config, Config)
    assert_type(entry._declarations, OrderedDict[Hashable, Declaration])
    assert_type(entry.alive, bool)
    entry._undeclare(("plugin", 1))
    assert_type(store._entry("group"), _ContainerEntry | _LeafEntry)
    group = store._container("group")
    assert_type(group, _ContainerEntry)
    assert_type(group.definition.config, ContainerConfig)
    assert_type(group.children["value"], _ContainerEntry | _LeafEntry)
    field = store._leaf("group.value")
    assert_type(field, _LeafEntry)
    assert_type(field.definition.config, LeafConfig)
    assert_type(field.register(ctx.scope, "group.value", 1), Callable[[], None])
    assert_type(field.set(ctx.scope, "group.value", 1), None)
    assert_type(field.delete(ctx.scope, "group.value"), None)
    assert_type(field.exists(ctx.scope, local=True), bool)
    assert_type(_ScopedEntry().definition, EntryDef[LeafConfig])
    assert_type(_SharedEntry().definition, EntryDef[LeafConfig])
    assert_type(store.bind(ctx.scope, "value", identity), None)
    store.bind(ctx.scope, field, identity)  # type: ignore[arg-type]
    declaration: DeclarationTree = {
        "group": {"": container(), "value": leaf()},
        "empty": {},
    }
    _Store().declare(declaration=declaration)
    _Store().declare(store)  # type: ignore[arg-type]
    store.declare(declaration=declaration)
    ctx.declare(declaration=declaration)
    store.declare(None)  # type: ignore[arg-type]
    ctx.declare({0: leaf()})  # type: ignore[dict-item]
    ctx.declare({"bad": None})  # type: ignore[dict-item]
    ctx.declare({"copied": ctx.entry_def("")})  # type: ignore[dict-item]
    ctx.declare(store)  # type: ignore[arg-type]
    _Store().declare(mapping)  # type: ignore[arg-type]
    store.declare(mapping)  # type: ignore[arg-type]
    ctx.declare(mapping)  # type: ignore[arg-type]


def check_view_types(view: ContextView, path: str) -> None:
    assert_type(view.get("value"), Any)
    assert_type(view.exists("value"), bool)
    assert_type(view.keys(""), Iterable[str])
    assert_type(view.to_dict(""), dict[str, Any])
    assert_type(view.flatten(), dict[str, Any])
    view.get(None)  # type: ignore[arg-type]

"""Schema declarations use dict trees or another Schema, not arbitrary mappings."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Hashable, Iterable, Mapping
from typing import Any, TypeVar

from tests.compose_helpers import ValueLayer, collect_values
from typing_extensions import assert_type

from slyme.context import (
    Compose,
    Context,
    Identity,
    Metadata,
    Ref,
    RefConfig,
    RefContainerConfig,
    RefDeclaration,
    RefEntry,
    RefLeafConfig,
    Schema,
    Scope,
    ScopeBinding,
)
from slyme.context.core import ContextView
from slyme.context.schema import ContextKey, _Declaration

_T = TypeVar("_T")


def check_ref_types(ctx: Context, schema: Schema, ref: Ref[_T], value: _T) -> None:
    assert_type(schema.resolve(ref), Ref[_T])
    assert_type(schema.resolve_entry(ref), RefEntry[_T])
    assert_type(ctx.resolve(ref), Ref[_T])
    assert_type(ctx.resolve_entry(ref), RefEntry[_T])
    assert_type(ctx.get(ref), _T)
    assert_type(ctx.get(ref, None, local=True), _T | None)
    ctx.set(ref, value)
    ctx.register(ref, value)

    number: ContextKey[int] = Ref[int]("number")
    assert_type(ctx.get(number), int)
    assert_type(ctx.get(number, "missing"), int | str)
    assert_type(ctx.get(number, 0), int)
    assert_type(ctx.get("number"), Any)
    assert_type(ctx.get(Ref[ContextView]("group")), ContextView)
    ctx.set(number, 1)
    ctx.register(number, 1)
    ctx.set(number, "wrong")  # type: ignore[misc]
    ctx.register(number, "wrong")  # type: ignore[misc]
    ctx.set("number", "dynamic")
    ctx.register("number", "dynamic")


def check_types(ctx: Context, schema: Schema, mapping: Mapping[str, Any]) -> None:
    Context(parent=ctx, scope=ctx.scope)
    Context(data={})  # type: ignore[call-overload]
    Context(schema=schema)  # type: ignore[call-overload]
    assert_type(ctx.entries, tuple[RefEntry[Any], ...])
    assert_type(ctx.resolve("value"), Ref[Any])
    assert_type(ctx.resolve(Ref("value"), role="leaf"), Ref[Any])
    assert_type(ctx.resolve("", role="container"), Ref[Any])
    assert_type(ctx.flatten(), dict[Ref[Any], Any])
    assert_type(ctx.flatten("group"), dict[Ref[Any], Any])
    assert_type(ctx.flatten(Ref("group"), local=True), dict[Ref[Any], Any])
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
    assert_type(Context(bindings={values: identity}), Context)
    assert_type(
        Context(parent=ctx, scope=Scope(), bindings={Ref("value"): identity}), Context
    )
    assert_type(ctx.bind({"value": [identity], values: iter([identity])}), None)
    assert_type(ctx.bind({Ref("value"): ScopeBinding(), values: None}), None)
    assert_type(values.bind(ctx.scope, identity), None)
    assert_type(values.bind(ctx.scope, ScopeBinding()), None)
    assert_type(values.bind(ctx.scope, (identity,)), None)
    assert_type(values.bind(ctx.scope, None), None)
    ctx.bind({"value": "invalid"})  # type: ignore[dict-item]
    values.bind(ctx.scope, 1)  # type: ignore[arg-type]
    values.bind(ctx.scope)  # type: ignore[call-arg]
    assert_type(ctx.resolve_entry("value"), RefEntry[Any])
    assert_type(ctx.resolve_entry(Ref("value"), role=None), RefEntry[Any])
    assert_type(schema.entries, tuple[RefEntry[Any], ...])
    assert_type(schema.resolve(Ref("value"), role="leaf"), Ref[Any])
    assert_type(schema.resolve_entry("value"), RefEntry[Any])
    assert_type(schema.resolve_entry(Ref("value"), role=None), RefEntry[Any])
    assert_type(schema.resolve_entry("value").metadata, Mapping[str, Metadata])
    assert_type(Schema.leaf(), RefDeclaration)
    assert_type(Schema.container(), RefDeclaration)
    Schema.leaf(int)  # type: ignore[misc, arg-type]
    RefLeafConfig[int]()  # type: ignore[misc]
    marker = Metadata()
    annotated = Schema.leaf(metadata={"app.marker": marker})
    assert_type(annotated, RefDeclaration)
    assert_type(annotated.config, RefConfig)
    assert_type(RefLeafConfig().equals(RefContainerConfig()), bool)
    assert_type(annotated.metadata, Mapping[str, Metadata])
    assert_type(marker.equals(marker), bool)
    Schema.container(metadata={"app.marker": marker})
    Schema.leaf(metadata={"invalid": "text"})  # type: ignore[dict-item]
    config = Schema.leaf()
    entry = RefEntry(Ref[int]("value"))
    entry._declare(("plugin", 1), config)
    assert_type(entry.config, RefConfig)
    assert_type(entry._declarations, OrderedDict[Hashable, RefDeclaration])
    assert_type(entry.alive, bool)
    entry._undeclare(("plugin", 1))
    declaration: _Declaration = {
        "group": {"": Schema.container(), "value": Schema.leaf()},
        "empty": {},
    }
    Schema(declaration=declaration)
    Schema(schema)
    schema.declare(declaration=declaration)
    ctx.declare(declaration=declaration)
    ctx.declare(schema)
    Schema(mapping)  # type: ignore[arg-type]
    schema.declare(mapping)  # type: ignore[arg-type]
    ctx.declare(mapping)  # type: ignore[arg-type]


def check_view_types(view: ContextView, ref: Ref[Any]) -> None:
    assert_type(view.get("value"), Any)
    assert_type(view.exists("value"), bool)
    assert_type(view.keys(""), Iterable[str])
    assert_type(view.to_dict(""), dict[str, Any])
    assert_type(view.flatten(), dict[Ref[Any], Any])
    view.get(ref)  # type: ignore[arg-type]
    view.exists(ref)  # type: ignore[arg-type]
    view.keys(ref)  # type: ignore[arg-type]
    view.to_dict(ref)  # type: ignore[arg-type]

"""Context facet inference."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any, Literal

from typing_extensions import assert_type

from slyme.context import Context, EntryDef, Identity, Lifecycle, Scope, ScopeBinding
from slyme.context.core import ContextView
from slyme.context.store import _Store


def check_binding_types(ctx: Context, field: str, scope: Scope) -> None:
    assert_type(ctx.binding(field), ScopeBinding | None)
    assert_type(ctx.binding("value", scope), ScopeBinding | None)
    assert_type(ctx.identities(field), Iterator[Identity])
    assert_type(ctx.identities(field, scope, local=True), Iterator[Identity])
    ctx.identities(field, "wrong")  # type: ignore[arg-type]


def check_path_types(ctx: Context, store: _Store, field: str) -> None:
    assert_type(ctx.entry_def(field), EntryDef)
    assert_type(store.entry_def(field), EntryDef)
    assert_type(ctx.set(field, 1), None)
    assert_type(ctx.delete(field), None)
    assert_type(ctx.register(field, 1), Callable[[], None])


def check_observation_properties(ctx: Context, lifecycle: Lifecycle, view: ContextView):
    assert_type(
        ctx.state, Literal["active", "dispose_pending", "disposing", "disposed"]
    )
    assert_type(
        lifecycle.state, Literal["active", "dispose_pending", "disposing", "disposed"]
    )
    assert_type(view.context, Context[Any])
    assert_type(view.path, str)


class Plugin:
    def __init__(self, ctx: Context[Plugin]) -> None:
        self.ctx = ctx


class Job:
    def __init__(self, ctx: Context[Job]) -> None:
        self.ctx = ctx


def check_types(ctx: Context) -> None:
    assert_type(ctx, Context[Any])
    assert_type(ctx.facet, Any)
    assert_type(Context(), Context[Any])
    assert_type(Context[None]().facet, None)
    assert_type(Context(facet_factory=None), Context[Any])
    assert_type(Context(facet_factory=Plugin), Context[Plugin])
    assert_type(Context[Plugin](facet_factory=Plugin).facet, Plugin)
    assert_type(Context(dispose_mode="sequential"), Context[Any])
    assert_type(
        Context(parent=None, scope=Scope(), facet_factory=Plugin), Context[Plugin]
    )
    assert_type(Context(parent=ctx, dispose_mode="batch"), Context[Any])
    assert_type(
        Context(parent=ctx, dispose_mode="batch", facet_factory=Plugin), Context[Plugin]
    )
    plugin_ctx = ctx.fork(facet_factory=Plugin)
    assert_type(plugin_ctx, Context[Plugin])
    assert_type(plugin_ctx.facet, Plugin)
    assert_type(plugin_ctx.facet.ctx, Context[Plugin])
    assert_type(plugin_ctx.parent, Context[Any] | None)
    assert_type(plugin_ctx.root, Context[Any])
    assert_type(plugin_ctx.children, tuple[Context[Any], ...])
    assert_type(plugin_ctx.fork(), Context[Any])
    assert_type(plugin_ctx.fork(facet_factory=None), Context[Any])
    assert_type(plugin_ctx.fork(facet_factory=Job), Context[Job])
    assert_type(plugin_ctx.derive(), Context[Any])
    assert_type(plugin_ctx.derive(facet_factory=None), Context[Any])
    assert_type(plugin_ctx.derive(facet_factory=Job), Context[Job])
    assert_type(ctx.derive(bindings={}, facet_factory=Plugin).facet, Plugin)
    assert_type(ctx.fork(facet_factory=lambda child: "value"), Context[str])
    assert_type(ctx.derive(facet_factory=lambda child: None), Context[None])
    generic: Context[object] = plugin_ctx
    assert_type(generic.facet, object)
    plugin_ctx.facet = Plugin(plugin_ctx)  # type: ignore[misc]
    Context[int](facet_factory=Plugin)  # type: ignore[arg-type]
    Context(dispose_mode="batch")  # type: ignore[call-overload]
    Context(parent=None, dispose_mode="batch")  # type: ignore[call-overload]
    Context(scope=Scope(), dispose_mode="batch")  # type: ignore[call-overload]

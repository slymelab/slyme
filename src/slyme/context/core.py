# Copyright 2026 The SlymeLab Team
# SPDX-License-Identifier: MIT

from __future__ import annotations

from collections.abc import Awaitable, Callable, Generator, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Generic, Literal, overload

from typing_extensions import TypeVar

from slyme.execution import continuation, once

from .default import _declare_defaults, _install_defaults
from .lifecycle import Lifecycle, _Cleanup, _Disposer, _Effect
from .scope import Binding, Identity, Scope, ScopeBinding
from .store import _CONTAINER, ContextPathError, DeclarationTree, EntryDef, _Store
from .store import _MISSING as _STORE_MISSING

_T = TypeVar("_T", default=Any)
_F = TypeVar("_F", default=Any, covariant=True)
_Missing = Enum("_Missing", ["MARK"])
_MISSING = _Missing.MARK
Bindings = Mapping[str, Binding]


@dataclass(frozen=True, repr=False, eq=False, init=False)
class Context(Generic[_F]):
    """Coordinate shared declarations and data with one owned Lifecycle.

    Forks retain the same store reference for their entire lifetime;
    its contents can change but the store cannot be replaced on a Context.
    Store mutations are not reentrant. Iterators and finalizers must not
    modify the same store during a mutation, even through another Context.
    Context owns the parent/child tree; Lifecycle owns effects, disposal mode,
    and disposal state.
    Roots install independent ScopedCompose providers under `$`. Their instances
    are shared in the store; their contributions still follow the bound Scope.
    The optional facet is a per-Context business object, created synchronously
    and retained after disposal. It is not inherited or automatically disposed.
    """

    parent: Context | None = field(init=False)
    scope: Scope = field(init=False)
    root: Context = field(init=False)
    facet: _F = field(init=False)
    _children: dict[Context, _Effect] = field(init=False)
    _store: _Store = field(init=False)
    _lifecycle: Lifecycle = field(init=False)

    @overload
    def __init__(
        self,
        *,
        parent: None = None,
        scope: Scope | None = None,
        bindings: Bindings | None = None,
        dispose_mode: Literal["sequential"] = "sequential",
        facet_factory: Callable[[Context[_F]], _F] | None = None,
    ) -> None: ...
    @overload
    def __init__(
        self,
        *,
        parent: Context,
        scope: Scope | None = None,
        bindings: Bindings | None = None,
        dispose_mode: Literal["sequential", "batch"] = "sequential",
        facet_factory: Callable[[Context[_F]], _F] | None = None,
    ) -> None: ...
    def __init__(
        self,
        *,
        parent: Context | None = None,
        scope: Scope | None = None,
        bindings: Bindings | None = None,
        dispose_mode: Literal["sequential", "batch"] = "sequential",
        facet_factory: Callable[[Context[_F]], _F] | None = None,
    ) -> None:
        """Create a lifetime and data view, then construct the facet if supplied.

        The factory receives this initialized Context but must not read its
        facet before returning. Prefer registering effects after construction;
        failure rollback cannot await asynchronous setup or cleanup.
        Roots require sequential disposal to preserve defaults during cleanup.
        Path bindings apply after root path declaration but before default writes
        and facet construction. A child shares the parent's Scope unless given one.
        An explicit child Scope must be at or below the root Context's Scope.
        """
        # Root defaults must outlive all child and user effect cleanup.
        if parent is None and dispose_mode != "sequential":
            raise ValueError("Root Context requires sequential disposal.")
        if parent is not None:
            parent._lifecycle.assert_active()
            root_scope = parent.root.scope
            if scope is not None and not any(
                ancestor is root_scope for ancestor in scope.lineage()
            ):
                raise ValueError(
                    "Child Scope must be the root Context's Scope or its descendant."
                )
            store = parent._store
            bound_scope = parent.scope if scope is None else scope
        else:
            store = _Store()
            bound_scope = Scope() if scope is None else scope

        object.__setattr__(self, "parent", parent)
        object.__setattr__(self, "scope", bound_scope)
        object.__setattr__(self, "root", self if parent is None else parent.root)
        object.__setattr__(self, "_children", {})
        object.__setattr__(self, "_store", store)
        object.__setattr__(
            self, "_lifecycle", Lifecycle(self, dispose_mode=dispose_mode)
        )
        object.__setattr__(self, "_finalize", once(self._finalize))
        if parent is not None:
            effect = parent._lifecycle._register_effect(lambda: self.dispose)
            parent._children[self] = effect
            effect.setup()
        try:
            store.acquire_scope(self, bound_scope)
            if parent is None:
                _declare_defaults(self)
            if bindings is not None:
                store.install_bindings(bound_scope, bindings)
            if parent is None:
                _install_defaults(self)
            object.__setattr__(
                self,
                "facet",
                facet_factory(self) if facet_factory is not None else None,
            )
        except BaseException:
            # NOTE: Internal initialization is synchronous. A facet factory that
            # registers asynchronous cleanup cannot rely on this rollback to await it.
            self.dispose()
            raise

    def _finalize(self) -> None:
        """Finish internal bookkeeping once after effect cleanup, retaining failure."""
        try:
            # NOTE: acquire_scope must register this viewer for the entire Scope
            # lineage before restoring bindings; release relies on those registrations
            # even when construction fails.
            self._store.release_scope(self, self.scope)
        finally:
            if self.parent is None:
                self._store.dispose()
            else:
                self.parent._children.pop(self).finalize()

    @property
    def state(self) -> Literal["active", "dispose_pending", "disposing", "disposed"]:
        """Return this Context's lifecycle state, including after disposal."""
        return self._lifecycle.state

    @property
    def dispose_mode(self) -> Literal["sequential", "batch"]:
        """Return the immutable disposal mode owned by this Context's Lifecycle."""
        return self._lifecycle.dispose_mode

    @property
    def children(self) -> tuple[Context, ...]:
        """Snapshot children in creation order, retaining those still disposing."""
        return tuple(self._children)

    @property
    def entry_defs(self) -> Mapping[str, EntryDef]:
        """Return a read-only snapshot including containers and unset leaves."""
        self._lifecycle.assert_readable()
        return self._store.entry_defs

    def entry_def(
        self,
        path: str,
        *,
        role: Literal["leaf", "container"] | None = None,
    ) -> EntryDef:
        """Return the read-only definition, whether or not a value is installed."""
        self._lifecycle.assert_readable()
        return self._store.entry_def(path, role=role)

    def declare(self, declaration: DeclarationTree) -> Callable[[], None]:
        """Declare shared paths with cleanup owned by this Context."""
        return self._lifecycle.effect(lambda: self._store.declare(declaration))

    @overload
    def effect(self, setup: Callable[[], Callable[[], None]]) -> Callable[[], None]: ...
    @overload
    def effect(self, setup: Callable[[], _Cleanup]) -> _Disposer: ...
    @overload
    def effect(
        self, setup: Callable[[], Awaitable[_Cleanup]]
    ) -> Awaitable[_Disposer]: ...
    def effect(
        self, setup: Callable[[], _Cleanup | Awaitable[_Cleanup]]
    ) -> _Disposer | Awaitable[_Disposer]:
        """Own setup and cleanup; await asynchronous setup before using its result.

        Setup and cleanup must not dispose themselves, their owner, or an
        ancestor, or wait for disposal containing themselves. These reentrant
        calls and wait cycles are unsupported and are not checked.
        """
        return self._lifecycle.effect(setup)

    @continuation
    def dispose(self) -> Generator[Any, Any, None]:
        """Close the subtree, finish cleanup in dispose_mode, then release data.

        Contexts remain readable until their own release, but cannot be mutated.
        Sequential cleanup waits in LIFO order; batch cleanup joins all items.
        Await unfinished cleanup. Repeated calls share the same completion and error.
        """
        yield self._lifecycle.dispose.flat_call()

    @overload
    def fork(
        self,
        *,
        scope: Scope | None = None,
        bindings: Bindings | None = None,
        dispose_mode: Literal["sequential", "batch"] = "sequential",
        facet_factory: Callable[[Context[_T]], _T],
    ) -> Context[_T]: ...
    @overload
    def fork(
        self,
        *,
        scope: Scope | None = None,
        bindings: Bindings | None = None,
        dispose_mode: Literal["sequential", "batch"] = "sequential",
        facet_factory: None = None,
    ) -> Context: ...
    def fork(
        self,
        *,
        scope: Scope | None = None,
        bindings: Bindings | None = None,
        dispose_mode: Literal["sequential", "batch"] = "sequential",
        facet_factory: Callable[[Context], Any] | None = None,
    ) -> Context:
        """Create a base Context, sharing Scope but not subclass, mode, or facet."""
        return Context(
            parent=self,
            scope=scope,
            bindings=bindings,
            dispose_mode=dispose_mode,
            facet_factory=facet_factory,
        )

    def derive(
        self,
        *,
        bindings: Bindings | None = None,
        dispose_mode: Literal["sequential", "batch"] = "sequential",
        facet_factory: Callable[[Context[_T]], _T] | None = None,
    ) -> Context[_T]:
        """Fork a child with a fresh Scope inheriting this Context's Scope."""
        return self.fork(
            scope=self.scope.fork(),
            bindings=bindings,
            dispose_mode=dispose_mode,
            facet_factory=facet_factory,
        )

    def bind(self, path: str, binding: Binding) -> None:
        """Replace a scoped leaf's local binding, or remove it with None.

        The binding belongs to the Scope, not the Context making the edit.
        Rebinding never moves values. Until withdrawal a registration's
        writing Scope must keep its first Identity, but may change read fallbacks.
        """
        self._lifecycle.assert_active()
        self._store.bind(self.scope, path, binding)

    def get(
        self,
        path: str,
        default: Any = _MISSING,
        *,
        local: bool = False,
    ) -> Any:
        """Read a leaf value or live container view.

        Only leaf values are filtered by local or replaced by default.
        Declared containers always return a view, even when empty.
        """
        self._lifecycle.assert_readable()
        value = self._store.get(self.scope, path, local=local)
        if value is _CONTAINER:
            return ContextView(self, path)
        if value is not _STORE_MISSING:
            return value
        if default is _MISSING:
            raise ContextPathError(f"Context path {path!r} has no visible value.")
        return default

    def binding(self, path: str, scope: Scope | None = None) -> ScopeBinding | None:
        """Return a declared leaf's binding for this Scope or the specified Scope.

        Never inherit or create a binding. A shared leaf has one fixed binding
        for every Scope from declaration onward, even when empty.
        """
        self._lifecycle.assert_readable()
        return self._store.binding(self.scope if scope is None else scope, path)

    def identities(
        self, path: str, scope: Scope | None = None, *, local: bool = False
    ) -> Iterator[Identity]:
        """Iterate a leaf's lookup route, including Identities without values.

        Use this Context's store and default to its Scope. Local lookup selects
        only the writable Identity. A shared leaf always has one fixed Identity.
        """
        self._lifecycle.assert_readable()
        return self._store.identities(
            self.scope if scope is None else scope, path, local=local
        )

    def exists(self, path: str, *, local: bool = False) -> bool:
        """Declared containers always exist; leaves require a visible value."""
        self._lifecycle.assert_readable()
        return self._store.exists(self.scope, path, local=local)

    def keys(self, path: str | None = None, *, local: bool = False) -> Iterable[str]:
        """Return child containers and visible leaf keys in declaration order."""
        self._lifecycle.assert_readable()
        return self._store.keys(self.scope, "" if path is None else path, local=local)

    def to_dict(
        self, path: str | None = None, *, local: bool = False
    ) -> dict[str, Any]:
        """Project all containers and visible leaves without copying values."""
        self._lifecycle.assert_readable()
        return self._store.to_dict(
            self.scope, "" if path is None else path, local=local
        )

    def flatten(
        self, path: str | None = None, *, local: bool = False
    ) -> dict[str, Any]:
        """Return a container's visible leaves keyed by absolute paths; default to root."""
        self._lifecycle.assert_readable()
        return self._store.flatten(
            self.scope, "" if path is None else path, local=local
        )

    def set(self, path: str, value: Any) -> None:
        """Assign the local value, or the single store-wide value for a shared leaf."""
        self._lifecycle.assert_active()
        self._store.set(self.scope, path, value)

    def delete(self, path: str) -> None:
        """Delete local and shared assignments, rejecting register-mode descendants."""
        self._lifecycle.assert_active()
        self._store.delete(self.scope, path)

    def register(self, path: str, value: Any) -> Callable[[], None]:
        """Install an owned register-mode value and return its exact early disposer."""
        return self._lifecycle.effect(
            lambda: self._store.register(self.scope, path, value)
        )


@dataclass(frozen=True, slots=True, repr=False)
class ContextView:
    """Live subtree access through get, exists, keys, to_dict, and flatten.

    Paths are relative strings; the empty string addresses this subtree itself.
    Reads use the owning Context's visibility and lifecycle.
    """

    context: Context
    path: str

    def _absolute_path(self, path: str) -> str:
        if not self.path:
            return path
        if not path:
            return self.path
        return ".".join((self.path, path))

    def get(
        self,
        path: str,
        default: Any = _MISSING,
        *,
        local: bool = False,
    ) -> Any:
        return self.context.get(self._absolute_path(path), default, local=local)

    def exists(self, path: str, *, local: bool = False) -> bool:
        return self.context.exists(self._absolute_path(path), local=local)

    def keys(
        self,
        path: str = "",
        *,
        local: bool = False,
    ) -> Iterable[str]:
        return self.context.keys(self._absolute_path(path), local=local)

    def flatten(self, *, local: bool = False) -> dict[str, Any]:
        """Return this subtree's visible leaves keyed by absolute paths."""
        return self.context.flatten(self.path, local=local)

    def to_dict(
        self,
        path: str = "",
        *,
        local: bool = False,
    ) -> dict[str, Any]:
        return self.context.to_dict(self._absolute_path(path), local=local)

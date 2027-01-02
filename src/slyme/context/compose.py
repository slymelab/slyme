# Copyright 2026 The SlymeLab Team
# SPDX-License-Identifier: MIT

"""Reversible contributions to scoped or shared application-defined layers."""

from __future__ import annotations

import weakref
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any, Concatenate, Generic, ParamSpec, Protocol, TypeAlias, TypeVar

from slyme.execution import once

from .scope import Binding, Identity, Scope, ScopeBinding, identities, normalize_binding

__all__ = [
    "Compose",
    "ComposeLayer",
    "ComposeLayerInit",
    "ComposeRegistration",
    "ScopedCompose",
    "ScopedLayerInit",
    "ScopedRegistration",
    "SharedCompose",
]

_RegisterP = ParamSpec("_RegisterP")
_ResolveP = ParamSpec("_ResolveP")
_ResultT = TypeVar("_ResultT", covariant=True)


class Compose(Protocol[_RegisterP, _ResolveP, _ResultT]):
    """Contribute and resolve with independent business signatures."""

    def register(
        self, /, *args: _RegisterP.args, **kwargs: _RegisterP.kwargs
    ) -> Callable[[], None]: ...

    def resolve(
        self, /, *args: _ResolveP.args, **kwargs: _ResolveP.kwargs
    ) -> _ResultT: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class ComposeLayerInit:
    """Common input to a layer factory, independent of Scope."""


class ComposeRegistration:
    """Unique token for one registration."""

    __slots__ = ()


_RegistrationT = TypeVar(
    "_RegistrationT", bound=ComposeRegistration, contravariant=True
)


class ComposeLayer(Protocol[_RegistrationT, _RegisterP]):
    """Store a contribution and return its synchronous, exact cleanup.

    Leave the layer unchanged on failure. Register only through the owning
    Compose. Neither registration nor cleanup may mutate it recursively.
    The Compose invokes each cleanup at most once.
    """

    def register(
        self,
        registration: _RegistrationT,
        /,
        *args: _RegisterP.args,
        **kwargs: _RegisterP.kwargs,
    ) -> Callable[[], None]: ...


_ComposeT = TypeVar("_ComposeT")
_Query: TypeAlias = Callable[Concatenate[_ComposeT, _ResolveP], _ResultT]

# Capture the query separately so a lambda does not erase the inferred layer type.
_QueryT = TypeVar("_QueryT", bound=Callable[..., Any], covariant=True)
_SharedLayerT = TypeVar(
    "_SharedLayerT", bound=ComposeLayer[ComposeRegistration, ...], covariant=True
)


class SharedCompose(Generic[_SharedLayerT, _QueryT]):
    """Share one layer without Scopes or bindings.

    The factory receives a ComposeLayerInit on the first registration.
    The final withdrawal releases the layer.
    """

    __slots__ = ("_factory", "_query", "_layer", "_registrations", "__weakref__")

    def __init__(
        self,
        *,
        factory: Callable[[ComposeLayerInit], _SharedLayerT],
        query: _QueryT,
    ) -> None:
        self._factory = factory
        self._query = query
        self._layer: _SharedLayerT | None = None
        self._registrations: set[ComposeRegistration] = set()

    def register(
        self: SharedCompose[ComposeLayer[ComposeRegistration, _RegisterP], _QueryT],
        /,
        *args: _RegisterP.args,
        **kwargs: _RegisterP.kwargs,
    ) -> Callable[[], None]:
        """Register in the shared layer and return a once-only disposer."""
        layer = self._layer
        if layer is None:
            layer = self._factory(ComposeLayerInit())

        token = ComposeRegistration()
        cleanup = layer.register(token, *args, **kwargs)
        self._layer = layer
        self._registrations.add(token)

        @once
        def dispose() -> None:
            self._registrations.remove(token)
            if not self._registrations:
                self._layer = None
            cleanup()

        return dispose

    def resolve(
        self: SharedCompose[
            _SharedLayerT,
            _Query[SharedCompose[_SharedLayerT, Any], _ResolveP, _ResultT],
        ],
        /,
        *args: _ResolveP.args,
        **kwargs: _ResolveP.kwargs,
    ) -> _ResultT:
        """Forward business arguments to the configured query."""
        return self._query(self, *args, **kwargs)

    @property
    def layer(self) -> _SharedLayerT | None:
        """The live layer, or None when there are no registrations."""
        return self._layer

    def __len__(self) -> int:
        return len(self._registrations)


@dataclass(frozen=True, slots=True, kw_only=True)
class ScopedLayerInit(ComposeLayerInit):
    """The writable Identity of a new scoped layer."""

    identity: Identity


@dataclass(frozen=True, eq=False, slots=True)
class ScopedRegistration(ComposeRegistration):
    """A registration tied to its original Scope and binding, even after rebinding."""

    scope: Scope
    binding: ScopeBinding


_ScopedLayerT = TypeVar(
    "_ScopedLayerT", bound=ComposeLayer[ScopedRegistration, ...], covariant=True
)


@dataclass(slots=True)
class _Bucket(Generic[_ScopedLayerT]):
    layer: _ScopedLayerT
    registrations: set[ScopedRegistration] = field(default_factory=set)


class ScopedCompose(Generic[_ScopedLayerT, _QueryT]):
    """One layer per writable Identity. Queries choose which layers to read.

    The factory receives a ScopedLayerInit with the writable Identity.
    Rebinding affects future lookups and writes, not existing registrations.
    Each contribution retains its originating Scope until withdrawn. Snapshot
    selected values before calling code that may mutate the Compose.
    """

    __slots__ = ("_factory", "_query", "_scope_bindings", "_buckets", "__weakref__")

    def __init__(
        self,
        *,
        factory: Callable[[ScopedLayerInit], _ScopedLayerT],
        query: _QueryT,
    ) -> None:
        self._factory = factory
        self._query = query
        self._scope_bindings: weakref.WeakKeyDictionary[Scope, ScopeBinding] = (
            weakref.WeakKeyDictionary()
        )
        self._buckets: dict[Identity, _Bucket[_ScopedLayerT]] = {}

    def register(
        self: ScopedCompose[ComposeLayer[ScopedRegistration, _RegisterP], _QueryT],
        scope: Scope,
        /,
        *args: _RegisterP.args,
        **kwargs: _RegisterP.kwargs,
    ) -> Callable[[], None]:
        """Register in the first Identity and return a once-only disposer."""
        binding = self._scope_bindings.get(scope)
        if binding is None:
            binding = self._scope_bindings[scope] = ScopeBinding()
        identity = binding.identity
        bucket = self._buckets.get(identity)
        if bucket is None:
            bucket = _Bucket(self._factory(ScopedLayerInit(identity=identity)))

        token = ScopedRegistration(scope, binding)
        cleanup = bucket.layer.register(token, *args, **kwargs)
        if not bucket.registrations:
            self._buckets[identity] = bucket
        bucket.registrations.add(token)

        @once
        def dispose() -> None:
            bucket.registrations.remove(token)
            if not bucket.registrations:
                del self._buckets[identity]
            cleanup()

        return dispose

    def resolve(
        self: ScopedCompose[
            _ScopedLayerT,
            _Query[ScopedCompose[_ScopedLayerT, Any], _ResolveP, _ResultT],
        ],
        /,
        *args: _ResolveP.args,
        **kwargs: _ResolveP.kwargs,
    ) -> _ResultT:
        """Forward business arguments to the configured query."""
        return self._query(self, *args, **kwargs)

    def bind(self, scope: Scope, binding: Binding) -> None:
        """Replace a Scope's binding, or remove it with None."""
        selected = normalize_binding(binding)
        if selected is None:
            self._scope_bindings.pop(scope, None)
        else:
            self._scope_bindings[scope] = selected

    def binding(self, scope: Scope) -> ScopeBinding | None:
        """Return this Scope's own binding without inheriting or creating one."""
        return self._scope_bindings.get(scope)

    def identities(
        self, scope: Scope | None = None, *, local: bool = False
    ) -> Iterator[Identity]:
        """Yield the lookup route including empty slots, or all live layer keys."""
        if scope is None:
            if local:
                raise ValueError("local=True requires a Scope.")
            return iter(self._buckets)
        return identities(scope, self._scope_bindings, local=local)

    def layer(self, identity: Identity) -> _ScopedLayerT | None:
        """Look up one layer directly, without visibility filtering or creation."""
        bucket = self._buckets.get(identity)
        return None if bucket is None else bucket.layer

    def layers(
        self, scope: Scope | None = None, *, local: bool = False
    ) -> Iterator[_ScopedLayerT]:
        """Iterate existing layers in lookup order, or all layers without a Scope."""
        for identity in self.identities(scope, local=local):
            layer = self.layer(identity)
            if layer is not None:
                yield layer

    def __len__(self) -> int:
        """Count registrations independently of layer contents."""
        return sum(len(bucket.registrations) for bucket in self._buckets.values())

    def __bool__(self) -> bool:
        return bool(self._buckets)

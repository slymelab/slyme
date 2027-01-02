"""Layer tokens and the independent signatures of registration and queries."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

from typing_extensions import assert_type

from slyme.context import (
    Compose,
    ComposeLayer,
    ComposeLayerInit,
    ComposeRegistration,
    Identity,
    Scope,
    ScopeBinding,
    ScopedCompose,
    ScopedLayerInit,
    ScopedRegistration,
    SharedCompose,
)


class Named:
    def register(
        self, token: ComposeRegistration, /, name: str, *, rank: int = 0
    ) -> Callable[[], None]:
        return lambda: None


class ScopedOnly:
    def register(self, token: ScopedRegistration, /, value: int) -> Callable[[], None]:
        assert_type(token.scope, Scope)
        assert_type(token.binding, ScopeBinding)
        return lambda: None


def make_layer(init: ComposeLayerInit) -> Named:
    return Named()


def make_scoped_layer(init: ScopedLayerInit) -> Named:
    assert_type(init.identity, Identity)
    return make_layer(init)


def find(
    tools: ScopedCompose[Named, Any], scope: Scope, name: str, *, local: bool = False
) -> str:
    assert_type(tools.layers(scope, local=local), Iterator[Named])
    return name


def count(values: SharedCompose[Named, Any]) -> int:
    assert_type(values.layer, Named | None)
    return len(values)


def label(values: SharedCompose[Named, Any], *, query: str) -> str:
    return query + str(len(values))


def check_factories(identity: Identity) -> None:
    ComposeLayerInit().identity  # type: ignore[attr-defined]
    assert_type(ScopedLayerInit(identity=identity).identity, Identity)
    ScopedCompose(factory=make_scoped_layer, query=find)
    SharedCompose(factory=make_scoped_layer, query=count)  # type: ignore[arg-type]
    SharedCompose(factory=Named, query=count)  # type: ignore[arg-type]


def check(scope: Scope, identity: Identity, token: ComposeRegistration) -> None:
    token.scope  # type: ignore[attr-defined]
    token.binding  # type: ignore[attr-defined]
    layer: ComposeLayer[ScopedRegistration, [str]] = Named()
    layer.register(token, "a")  # type: ignore[arg-type]
    scoped = ScopedCompose(factory=make_layer, query=find)
    shared = SharedCompose(factory=make_layer, query=count)
    assert_type(scoped.register(scope, "a", rank=1), Callable[[], None])
    assert_type(shared.register(name="a", rank=1), Callable[[], None])
    assert_type(scoped.binding(scope), ScopeBinding | None)
    assert_type(scoped.identities(), Iterator[Identity])
    assert_type(scoped.layer(identity), Named | None)
    assert_type(scoped.layers(), Iterator[Named])
    assert_type(scoped.resolve(scope, "a", local=True), str)
    assert_type(shared.resolve(), int)
    labels = SharedCompose(factory=make_layer, query=label)
    assert_type(labels.resolve(query="tool"), str)
    labels.resolve(query=42)  # type: ignore[arg-type]
    SharedCompose(factory=make_layer)  # type: ignore[call-arg]
    ScopedCompose(factory=make_layer)  # type: ignore[call-arg]
    SharedCompose(factory=make_layer, query=None)  # type: ignore[type-var]
    ScopedCompose(factory=make_layer, query=None)  # type: ignore[type-var]
    scoped.register(scope, 1)  # type: ignore[arg-type]
    scoped.register(scope, "a", rank="bad")  # type: ignore[arg-type]
    scoped.register(scope, "a", unknown=True)  # type: ignore[call-arg]
    scoped.register(scope)  # type: ignore[call-arg]
    shared.register(scope)  # type: ignore[arg-type]
    shared.layer = Named()  # type: ignore[misc]
    shared.bind(scope, identity)  # type: ignore[attr-defined]
    shared.layers()  # type: ignore[attr-defined]
    scoped.resolve(scope, 42)  # type: ignore[arg-type]
    shared.resolve(scope)  # type: ignore[call-arg]
    shared.resolve(query=label)  # type: ignore[call-arg]
    scoped.resolve(scope, "a", True)  # type: ignore[misc]
    scoped_only = ScopedCompose(factory=lambda _: ScopedOnly(), query=len)
    scoped_only.register(scope, 1)
    SharedCompose(factory=lambda _: ScopedOnly(), query=len)  # type: ignore[type-var]
    scoped_lambda = ScopedCompose(factory=lambda _: Named(), query=lambda c: len(c))
    assert_type(scoped_lambda.layers(scope), Iterator[Named])
    assert_type(scoped_lambda.resolve(), int)
    scoped_lambda.register(scope, 1)  # type: ignore[arg-type]
    shared_lambda = SharedCompose(factory=make_layer, query=lambda c: len(c))
    assert_type(shared_lambda.layer, Named | None)
    shared_lambda.register("ok")
    shared_lambda.register(1)  # type: ignore[arg-type]
    assert_type(shared_lambda.resolve(), int)
    use_scoped(scoped)
    use_shared(shared)
    use_shared(scoped)  # type: ignore[arg-type]
    use_shared(ThirdParty())


def use_scoped(values: Compose[[Scope, str], [Scope, str], str]) -> None:
    assert_type(values.register(Scope(), "x"), Callable[[], None])
    assert_type(values.resolve(Scope(), "x"), str)


def use_shared(values: Compose[[str], [], int]) -> None:
    assert_type(values.register("x"), Callable[[], None])
    assert_type(values.resolve(), int)


class ThirdParty:
    def register(self, value: str) -> Callable[[], None]:
        return lambda: None

    def resolve(self) -> int:
        return 1

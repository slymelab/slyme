"""Application-defined storage and queries used by composition tests."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, TypeVar

from slyme.context import ComposeLayerInit, ComposeRegistration, Scope, ScopedCompose

_T = TypeVar("_T")
_K = TypeVar("_K")
_V = TypeVar("_V")


class ValueLayer(dict[ComposeRegistration, _T]):
    def __init__(self, init: ComposeLayerInit) -> None:
        super().__init__()
        self.init = init

    def register(
        self, registration: ComposeRegistration, /, value: _T
    ) -> Callable[[], None]:
        self[registration] = value

        def dispose() -> None:
            del self[registration]

        return dispose


def collect_values(
    compose: ScopedCompose[ValueLayer[_T], Any], scope: Scope, *, local: bool = False
) -> tuple[_T, ...]:
    return tuple(
        value
        for layer in compose.layers(scope, local=local)
        for value in layer.values()
    )


def first_value(compose: ScopedCompose[ValueLayer[_T], Any], scope: Scope) -> _T:
    for layer in compose.layers(scope):
        for value in layer.values():
            return value
    raise LookupError("no value")


def merge_values(
    compose: ScopedCompose[ValueLayer[Mapping[_K, _V]], Any], scope: Scope
) -> dict[_K, _V]:
    result: dict[_K, _V] = {}
    for layer in compose.layers(scope):
        for mapping in layer.values():
            for key, value in mapping.items():
                result.setdefault(key, value)
    return result

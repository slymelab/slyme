# Copyright 2026 The SlymeLab Team
# SPDX-License-Identifier: MIT

"""Root-owned default contributions for Context.

Only immutable rule definitions are shared between applications. Mutable
compositions are installed separately for each root Context.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Generic, TypeVar

from slyme.tree import TreeRules
from slyme.tree.common import DATA_RULES

from .compose import Compose, ComposeRegistration
from .store import leaf

if TYPE_CHECKING:
    from slyme.node.eval import BatchEvaluatorFunc

    from .core import Context

__all__: list[str] = []

_T = TypeVar("_T")


@dataclass
class TreeLayer:
    """Tree rule registrations with one handler per exact class in this layer."""

    rules: dict[ComposeRegistration, TreeRules] = field(
        default_factory=dict, init=False
    )
    _classes: set[type] = field(default_factory=set, init=False)

    def register(
        self, registration: ComposeRegistration, /, rules: TreeRules
    ) -> Callable[[], None]:
        for cls in rules.handlers:
            if cls in self._classes:
                raise ValueError(f"Type {cls!r} is already registered in this layer.")
        self.rules[registration] = rules
        self._classes.update(rules.handlers)

        def dispose() -> None:
            self._classes.difference_update(self.rules.pop(registration).handlers)

        return dispose

    @staticmethod
    def merge(layers: Iterable[TreeLayer]) -> TreeRules:
        """Merge registered Tree rules in visible layer and registration order."""
        return TreeRules.merge(
            tuple(rule for layer in layers for rule in layer.rules.values())
        )


@dataclass
class TypeLayer(Generic[_T]):
    """Registrations with one value per exact class in this layer."""

    entries: dict[type, _T] = field(default_factory=dict, init=False)

    def register(
        self, registration: ComposeRegistration, /, entries: Mapping[type, _T]
    ) -> Callable[[], None]:
        classes = tuple(entries)
        for cls in classes:
            if cls in self.entries:
                raise ValueError(f"Type {cls!r} is already registered in this layer.")
        self.entries.update(entries)

        def dispose() -> None:
            for cls in classes:
                del self.entries[cls]

        return dispose

    @staticmethod
    def merge(layers: Iterable[TypeLayer[_T]]) -> dict[type, _T]:
        """Snapshot visible entries, keeping the first value for each class."""
        result: dict[type, _T] = {}
        for layer in layers:
            for cls, value in layer.entries.items():
                result.setdefault(cls, value)
        return result


def _declare_defaults(ctx: Context) -> None:
    # Share each provider across the store, not its scoped contributions.
    provider = leaf(mode="register", scoped=False)
    ctx.declare(
        {
            "$": {
                "tree": {
                    "data": {"rules": provider},
                },
                "eval": {"handlers": provider},
                "inspection": {"tree_rules": provider},
            }
        }
    )


def _install_defaults(ctx: Context) -> None:
    # Lazy imports avoid the Context/Node import cycle.
    from slyme.inspection.common import COMMON_INSPECTION_TREE_RULES
    from slyme.node.core import Node
    from slyme.node.eval import node_evaluator, path_evaluator
    from slyme.node.inspection import NODE_INSPECTION_TREE_RULES

    from .inspection import CONTEXT_INSPECTION_TREE_RULES

    data = Compose(factory=lambda _: TreeLayer(), query=TreeLayer.merge)
    evaluators: Compose[
        TypeLayer[BatchEvaluatorFunc], dict[type, BatchEvaluatorFunc]
    ] = Compose(factory=lambda _: TypeLayer(), query=TypeLayer.merge)
    inspection_rules = Compose(factory=lambda _: TreeLayer(), query=TreeLayer.merge)
    ctx.register("$.tree.data.rules", data)
    ctx.register("$.eval.handlers", evaluators)
    ctx.register("$.inspection.tree_rules", inspection_rules)
    ctx.effect(lambda: data.register(ctx.scope, DATA_RULES))
    ctx.effect(
        lambda: evaluators.register(
            ctx.scope, {str: path_evaluator, Node: node_evaluator}
        )
    )
    ctx.effect(
        lambda: inspection_rules.register(
            ctx.scope,
            TreeRules.merge(
                (
                    NODE_INSPECTION_TREE_RULES,
                    CONTEXT_INSPECTION_TREE_RULES,
                    COMMON_INSPECTION_TREE_RULES,
                )
            ),
        )
    )

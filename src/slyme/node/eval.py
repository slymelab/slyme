# Copyright 2026 The SlymeLab Team
# SPDX-License-Identifier: MIT

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Generator, Sequence
from inspect import isawaitable
from typing import Any, TypeVar, cast

from slyme.context import Context
from slyme.execution import Continuation, FlatExec, continuation
from slyme.tree import flatten
from slyme.utils.exception import exception_group

from .core import AnyNode

__all__ = [
    "eval_tree",
    "BatchEvaluatorFunc",
]


BatchEvaluatorFunc = Callable[
    [Context, Sequence[Any]], Sequence[Any] | Awaitable[Sequence[Any]]
]

_T = TypeVar("_T")
_R = TypeVar("_R")


def _evaluate_item(
    call: Callable[[_T], _R | Awaitable[_R] | FlatExec[_R]],
    results: list[_R | None],
    errors: list[tuple[int, BaseException]],
    index: int,
    value: _T,
) -> Generator[Any, Any, None]:
    try:
        results[index] = yield (
            call.flat_call(value) if isinstance(call, Continuation) else call(value)
        )
    except BaseException as error:
        errors.append((index, error))


def _batch(
    values: Sequence[_T], call: Callable[[_T], _R | Awaitable[_R] | FlatExec[_R]]
) -> Generator[Any, Any, list[_R]]:
    """Return ordered values, or group failures after every item settles.

    Calls run inline before scheduling their asynchronous results. Item failures
    do not cancel siblings. Caller cancellation follows asyncio.gather without
    aggregating partial results. Failure groups contain only errors, in input
    order, with their original input indices recorded in the group message.
    """

    results: list[_R | None] = [None] * len(values)
    errors: list[tuple[int, BaseException]] = []
    pending: list[Awaitable[None]] = []

    for index, value in enumerate(values):
        result = yield FlatExec(
            _evaluate_item(call, results, errors, index, value), mode="start"
        )
        if isawaitable(result):
            pending.append(result)

    if pending:

        async def gather() -> None:
            # NOTE: There may be no running event loop when calling asyncio.gather,
            # so we wrap it in a coroutine.
            await asyncio.gather(*pending)

        yield gather()
    if errors:
        errors.sort(key=lambda item: item[0])
        raise exception_group(
            f"Evaluation failed at input indices {[index for index, _ in errors]}",
            [error for _, error in errors],
        )
    return cast(list[_R], results)


def _evaluate_group(
    ctx: Context,
    leaves: list[Any],
    batch: tuple[BatchEvaluatorFunc, tuple[list[int], list[Any]]],
) -> Generator[Any, Any, None]:
    evaluator, (indices, values) = batch
    result = yield (
        evaluator.flat_call(ctx, values)
        if isinstance(evaluator, Continuation)
        else evaluator(ctx, values)
    )
    for index, value in zip(indices, result, strict=True):
        leaves[index] = value


@continuation
def eval_tree(ctx: Context, tree: Any) -> Generator[Any, Any, Any]:
    """Evaluate registered leaves and reconstruct every Tree container.

    Every leaf must have an evaluator before any batch starts. Results are
    not recursively evaluated. Return an awaitable only for asynchronous work.
    Evaluators match the exact leaf type; subclasses require registration.
    Evaluator groups are independent batches and may execute concurrently.
    Effective tree rules and evaluator mappings are captured before traversal.
    """
    rules = ctx.get("$.tree.data.rules").resolve(ctx.scope)
    evaluators = ctx.get("$.eval.handlers").resolve(ctx.scope)
    leaves, tree_def = flatten(tree, rules=rules)
    eval_groups: dict[BatchEvaluatorFunc, tuple[list[int], list[Any]]] = {}
    for i, leaf in enumerate(leaves):
        evaluator = evaluators.get(type(leaf))
        if evaluator is None:
            raise TypeError(
                f"No evaluator registered for leaf type {type(leaf).__qualname__} "
                f"at input index {i}."
            )
        if evaluator not in eval_groups:
            eval_groups[evaluator] = ([], [])
        indices, values = eval_groups[evaluator]
        indices.append(i)
        values.append(leaf)
    batches = list(eval_groups.items())

    evaluation: Generator[Any, Any, list[None]] = _batch(
        batches, lambda batch: FlatExec(_evaluate_group(ctx, leaves, batch))
    )
    yield FlatExec(evaluation)
    return tree_def.unflatten(leaves)


# --- Evaluator Implementations ---
# Context paths
@continuation
def path_evaluator(
    ctx: Context, paths: Sequence[str]
) -> Generator[Any, Any, Sequence[Any]]:
    """Read paths and await stored values."""
    return (yield FlatExec(_batch(paths, ctx.get)))


def _evaluate_node(ctx: Context, node: AnyNode[_T]) -> Generator[Any, Any, _T]:
    child = ctx.derive()
    try:
        return (yield node.__call__.flat_call(child))
    finally:
        yield child.dispose.flat_call()


@continuation
def node_evaluator(
    ctx: Context, nodes: Sequence[AnyNode[Any]]
) -> Generator[Any, Any, Sequence[Any]]:
    """Evaluate every sibling and report failures after all children settle.

    Calls execute inline before their asynchronous results are scheduled.
    Each child disposes in finally, on success or failure. Cleanup failures
    replace evaluation failures using Python's exception chaining. Child failure
    never cancels siblings. Caller cancellation follows asyncio propagation and
    may leave Context-owned cleanup running after the evaluator exits.
    """

    return (
        yield FlatExec(_batch(nodes, lambda node: FlatExec(_evaluate_node(ctx, node))))
    )

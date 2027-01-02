from __future__ import annotations

import asyncio
import inspect
from typing import Any

import pytest

from slyme.context import Context, leaf
from slyme.context.core import ContextPathError
from slyme.execution import await_result
from slyme.node import Node, auto, eval_tree, node, wrap
from slyme.node.eval import node_evaluator
from slyme.tree import TreeAux, TreeHandler, TreeRules
from slyme.utils.exception import BaseExceptionGroup


def test_same_evaluator_batches_leaves_registered_under_multiple_types(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = []

    def evaluate(ctx, values):
        calls.append(list(values))
        return [str(value) for value in values]

    ctx = Context()
    ctx.effect(
        lambda: ctx.get("$.eval.handlers").register(
            ctx.scope, {int: evaluate, float: evaluate}
        )
    )
    assert eval_tree(ctx, [1, 1.5, 2]) == ["1", "1.5", "2"]
    assert calls == [[1, 1.5, 2]]
    ctx.dispose()


@pytest.mark.parametrize("adapt", [False, True])
def test_auto_async_result_can_be_created_before_starting_event_loop(
    adapt: bool,
) -> None:
    events = []

    @node(inject_ctx=True)
    async def child(ctx: Context, /) -> int:
        async def cleanup() -> None:
            await asyncio.sleep(0)
            events.append("cleanup")

        ctx.effect(lambda: cleanup)
        events.append("child")
        return 7

    @node(inject_ctx=True)
    def parent(ctx: Context, /, *, value: int) -> int:
        events.append("parent")
        return value

    ctx = Context()
    initial_effects = tuple(ctx._lifecycle._effects)
    graph = parent.partial(value=auto(child.partial()))
    pending = await_result(graph(ctx)) if adapt else graph(ctx)
    assert not events
    assert asyncio.run(await_result(pending)) == 7
    assert events == ["child", "cleanup", "parent"]
    assert tuple(ctx._lifecycle._effects) == initial_effects
    ctx.dispose()


async def test_concurrent_evaluations_keep_results_and_children_separate() -> None:
    root = Context()
    root.declare({"value": leaf()})
    contexts = [root.fork(scope=root.scope.fork()) for _ in range(2)]
    started = [asyncio.Event(), asyncio.Event()]

    @node(inject_ctx=True)
    async def read(ctx: Context, /, *, index: int) -> int:
        started[index].set()
        await started[1 - index].wait()
        return ctx.get("value") + 1

    for index, ctx in enumerate(contexts):
        ctx.set("value", index * 10)
    owned = [tuple(ctx._lifecycle._effects) for ctx in contexts]
    pending = [
        await_result(eval_tree(ctx, ["value", read.partial(index=index)]))
        for index, ctx in enumerate(contexts)
    ]
    assert await asyncio.wait_for(asyncio.gather(*pending), timeout=1) == [
        [0, 1],
        [10, 11],
    ]
    assert [tuple(ctx._lifecycle._effects) for ctx in contexts] == owned
    root.dispose()


@pytest.mark.parametrize("fail", [False, True])
async def test_evaluator_groups_run_concurrently_and_settle_before_reporting(
    monkeypatch: pytest.MonkeyPatch, fail: bool
) -> None:
    started = [asyncio.Event(), asyncio.Event()]
    failures = [ValueError("integer evaluator"), LookupError("string evaluator")]
    finished = []

    async def integers(ctx, values):
        started[0].set()
        await started[1].wait()
        finished.append(0)
        if fail:
            raise failures[0]
        return [value + 1 for value in values]

    async def strings(ctx, values):
        started[1].set()
        await started[0].wait()
        finished.append(1)
        if fail:
            raise failures[1]
        return [value.upper() for value in values]

    ctx = Context()
    ctx.effect(
        lambda: ctx.get("$.eval.handlers").register(
            ctx.scope, {int: integers, bytes: strings}
        )
    )
    pending = await_result(eval_tree(ctx, [1, b"a", 2, b"b"]))
    if fail:
        with pytest.raises(BaseExceptionGroup) as caught:
            await asyncio.wait_for(pending, timeout=1)
        assert caught.value.exceptions == tuple(failures)
    else:
        assert await asyncio.wait_for(pending, timeout=1) == [2, b"A", 3, b"B"]
    assert sorted(finished) == [0, 1]
    ctx.dispose()


@pytest.mark.parametrize("target", ["node", "layer", "eval_tree"])
async def test_auto_collects_ref_and_node_errors_across_groups(target: str) -> None:
    declaration = {"first": leaf(), "second": leaf()}
    ctx = Context()
    ctx.declare(declaration)
    initial_effects = tuple(ctx._lifecycle._effects)
    visited = []
    failure = ValueError("child failed")

    @node(inject_ctx=True)
    async def child(ctx: Context, /) -> int:
        ctx.effect(lambda: lambda: visited.append("cleanup"))
        visited.append("child")
        raise failure

    @node(inject_ctx=True)
    def parent(ctx: Context, /, *, values: Any) -> Any:
        visited.append("parent")
        return values

    @node(inject_ctx=True)
    def middleware(ctx: Context, /, *, wrapped: Node, values: Any) -> Any:
        visited.append("layer")
        return values

    values = ["first", "second", child.partial()]
    if target == "node":
        call = parent.partial(values=auto(values))
    elif target == "layer":
        call = wrap(
            middleware.partial(values=auto(values)), parent.partial(values=auto(None))
        )
    else:

        def call(ctx):
            return eval_tree(ctx, values)

    with pytest.raises(BaseExceptionGroup) as caught:
        await await_result(call(ctx))
    error = caught.value
    assert isinstance(error, BaseExceptionGroup)
    assert len(error.exceptions) == 2
    ref_errors, node_errors = error.exceptions
    assert isinstance(ref_errors, BaseExceptionGroup)
    assert len(ref_errors.exceptions) == 2
    assert all(isinstance(error, ContextPathError) for error in ref_errors.exceptions)
    assert isinstance(node_errors, BaseExceptionGroup)
    assert len(node_errors.exceptions) == 1
    child_error = node_errors.exceptions[0]
    assert child_error is failure
    assert visited == ["child", "cleanup"]
    assert tuple(ctx._lifecycle._effects) == initial_effects
    ctx.dispose()


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_auto_reports_cleanup_failures_with_node_exception_context(
    asynchronous: bool,
) -> None:
    events = []
    failures = [ValueError("first"), RuntimeError("second")]
    cleanup_failures = [OSError("first cleanup"), OSError("second cleanup")]

    @node(inject_ctx=True)
    def failing(ctx: Context, /, *, index: int) -> Any:
        def cleanup() -> None:
            events.append(("cleanup", index))
            raise cleanup_failures[index]

        def run() -> None:
            ctx.effect(lambda: cleanup)
            events.append(("run", index))
            raise failures[index]

        async def arun() -> None:
            await asyncio.sleep(0)
            run()

        return arun() if asynchronous else run()

    @node(inject_ctx=True)
    def successful(ctx: Context, /) -> int:
        ctx.effect(lambda: lambda: events.append(("cleanup", 2)))
        events.append(("run", 2))
        return 2

    ctx = Context()
    initial_effects = tuple(ctx._lifecycle._effects)
    with pytest.raises(BaseExceptionGroup) as caught:
        await await_result(
            node_evaluator(
                ctx,
                [
                    failing.partial(index=0),
                    failing.partial(index=1),
                    successful.partial(),
                ],
            )
        )
    assert len(caught.value.exceptions) == 2
    for index, failure in enumerate(failures):
        cleanup_error = caught.value.exceptions[index]
        assert isinstance(cleanup_error, BaseExceptionGroup)
        assert cleanup_error.exceptions == (cleanup_failures[index],)
        node_error = cleanup_error.__context__
        assert node_error is failure
    assert caught.value.__cause__ is None
    for index in range(3):
        assert events.count(("run", index)) == 1
        assert events.count(("cleanup", index)) == 1
    if not asynchronous:
        assert events == [
            (event, index) for index in range(3) for event in ("run", "cleanup")
        ]
    assert tuple(ctx._lifecycle._effects) == initial_effects
    ctx.dispose()


def test_auto_reports_retained_cleanup_failure_once() -> None:
    failure = RuntimeError("cleanup failed")
    events = []

    @node(inject_ctx=True)
    def first(ctx: Context, /) -> int:
        def cleanup() -> None:
            events.append("cleanup")
            raise failure

        ctx.effect(lambda: cleanup)
        return 1

    @node(inject_ctx=True)
    def second(ctx: Context, /) -> int:
        events.append("second")
        return 2

    ctx = Context()
    initial_effects = tuple(ctx._lifecycle._effects)
    with pytest.raises(BaseExceptionGroup) as caught:
        node_evaluator(ctx, [first.partial(), second.partial()])
    cleanup_error = caught.value.exceptions[0]
    assert isinstance(cleanup_error, BaseExceptionGroup)
    assert cleanup_error.exceptions == (failure,)
    assert len(caught.value.exceptions) == 1
    assert caught.value.__cause__ is None
    assert events == ["cleanup", "second"]
    assert tuple(ctx._lifecycle._effects) == initial_effects


async def test_sync_auto_failure_still_starts_async_siblings() -> None:
    visited = []

    @node(inject_ctx=True)
    def failing(ctx: Context, /) -> int:
        visited.append("sync")
        raise ValueError("failed")

    @node(inject_ctx=True)
    async def asynchronous(ctx: Context, /) -> int:
        visited.append("async")
        return 1

    ctx = Context()
    initial_effects = tuple(ctx._lifecycle._effects)
    pending = node_evaluator(ctx, [failing.partial(), asynchronous.partial()])
    assert inspect.isawaitable(pending)
    assert visited == ["sync"]
    with pytest.raises(BaseExceptionGroup):
        await pending
    assert visited == ["sync", "async"]
    assert tuple(ctx._lifecycle._effects) == initial_effects


async def test_auto_keeps_exception_objects_returned_as_data() -> None:
    first = ValueError("data")
    second = asyncio.CancelledError("also data")

    @node(inject_ctx=True)
    async def asynchronous(ctx: Context, /) -> BaseException:
        return first

    @node(inject_ctx=True)
    def synchronous(ctx: Context, /) -> BaseException:
        return second

    ctx = Context()
    initial_effects = tuple(ctx._lifecycle._effects)
    result = await await_result(
        node_evaluator(ctx, [asynchronous.partial(), synchronous.partial()])
    )
    assert result[0] is first and result[1] is second
    assert tuple(ctx._lifecycle._effects) == initial_effects


@pytest.mark.parametrize("fails", [False, True])
async def test_auto_disposes_child_before_siblings_finish(fails: bool) -> None:
    cleaned = asyncio.Event()
    release = asyncio.Event()
    failure = ValueError("child failed")

    @node(inject_ctx=True)
    async def child(ctx: Context, /) -> int:
        ctx.effect(lambda: cleaned.set)
        if fails:
            raise failure
        return 1

    @node(inject_ctx=True)
    async def waiting(ctx: Context, /) -> int:
        await release.wait()
        return 2

    ctx = Context()
    initial_effects = tuple(ctx._lifecycle._effects)
    task = asyncio.create_task(
        await_result(node_evaluator(ctx, [child.partial(), waiting.partial()]))
    )
    await cleaned.wait()
    assert not task.done()
    release.set()
    if fails:
        with pytest.raises(BaseExceptionGroup) as caught:
            await task
        node_error = caught.value.exceptions[0]
        assert node_error is failure
        assert len(caught.value.exceptions) == 1
    else:
        assert await task == [1, 2]
    assert tuple(ctx._lifecycle._effects) == initial_effects
    ctx.dispose()


async def test_business_cancellation_does_not_cancel_auto_siblings() -> None:
    operation = asyncio.create_task(asyncio.Event().wait())
    started = asyncio.Event()
    release = asyncio.Event()
    events = []

    @node(inject_ctx=True)
    async def cancelled(ctx: Context, /) -> int:
        ctx.effect(lambda: lambda: events.append("cleanup:cancelled"))
        await operation
        return 1

    @node(inject_ctx=True)
    async def sibling(ctx: Context, /) -> int:
        ctx.effect(lambda: lambda: events.append("cleanup:sibling"))
        started.set()
        await release.wait()
        events.append("sibling finished")
        return 2

    ctx = Context()
    initial_effects = tuple(ctx._lifecycle._effects)
    task = asyncio.create_task(
        await_result(node_evaluator(ctx, [cancelled.partial(), sibling.partial()]))
    )
    await started.wait()
    operation.cancel()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert not task.done()
    release.set()
    with pytest.raises(BaseExceptionGroup) as caught:
        await task
    assert isinstance(caught.value.exceptions[0], asyncio.CancelledError)
    assert "sibling finished" in events
    assert events.count("cleanup:cancelled") == 1
    assert events.count("cleanup:sibling") == 1
    assert tuple(ctx._lifecycle._effects) == initial_effects


async def test_caller_cancellation_waits_for_node_exit_before_disposal() -> None:
    started = asyncio.Event()
    exiting = asyncio.Event()
    release = asyncio.Event()
    cleaned = asyncio.Event()

    @node(inject_ctx=True)
    async def child(ctx: Context, /) -> int:
        ctx.effect(lambda: cleaned.set)
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            exiting.set()
            await release.wait()
            assert not cleaned.is_set()
        return 1

    ctx = Context()
    initial_effects = tuple(ctx._lifecycle._effects)
    task = asyncio.create_task(await_result(node_evaluator(ctx, [child.partial()])))
    await started.wait()
    task.cancel()
    await exiting.wait()
    assert not task.done()
    assert not cleaned.is_set()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert cleaned.is_set()
    assert tuple(ctx._lifecycle._effects) == initial_effects


@pytest.mark.parametrize("cleanup_fails", [False, True])
async def test_cancelled_auto_leaves_failure_cleanup_owned_by_context(
    cleanup_fails: bool,
) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    failure = ValueError("node failed")
    cleanup_failure = OSError("cleanup failed")
    events = []
    children: list[Context] = []

    @node(inject_ctx=True)
    def child(ctx: Context, /) -> int:
        children.append(ctx)

        async def cleanup() -> None:
            events.append("cleanup started")
            started.set()
            await release.wait()
            events.append("cleanup finished")
            if cleanup_fails:
                raise cleanup_failure

        ctx.effect(lambda: cleanup)
        raise failure

    ctx = Context()
    initial_effects = tuple(ctx._lifecycle._effects)
    task = asyncio.create_task(await_result(node_evaluator(ctx, [child.partial()])))
    await started.wait()
    try:
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert events == ["cleanup started"]
        assert children[0] in ctx.children
    finally:
        release.set()
        if cleanup_fails:
            with pytest.raises(BaseExceptionGroup) as caught:
                await await_result(children[0].dispose())
            assert caught.value.exceptions == (cleanup_failure,)
        else:
            await await_result(children[0].dispose())
    assert events == ["cleanup started", "cleanup finished"]
    assert tuple(ctx._lifecycle._effects) == initial_effects
    ctx.dispose()


def test_auto_custom_values_require_explicit_evaluator_registration() -> None:
    class CustomValue:
        def __init__(self, value):
            self.value = value

    ctx = Context()
    ctx.declare({"value": leaf()})
    ctx.set("value", 7)
    custom = CustomValue(3)

    @node(inject_ctx=True)
    def collect(ctx, *, values):
        return values

    graph = collect.partial(values=auto(["value", custom]))
    with pytest.raises(TypeError, match="CustomValue"):
        graph(ctx)
    remove = ctx.effect(
        lambda: ctx.get("$.eval.handlers").register(
            ctx.scope,
            {CustomValue: lambda ctx, values: [item.value for item in values]},
        )
    )
    assert graph(ctx) == [7, 3]
    remove()
    with pytest.raises(TypeError, match="CustomValue"):
        graph(ctx)
    ctx.dispose()


def test_auto_subclasses_require_explicit_evaluator_registration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class CustomPath(str):
        pass

    class CustomNode(Node[..., int]):
        pass

    ctx = Context()
    evaluators = ctx.get("$.eval.handlers")
    defaults = evaluators.resolve(ctx.scope)
    ctx.declare({"value": leaf()})
    ctx.set("value", 7)
    custom_path = CustomPath("value")
    custom_node = CustomNode(func=lambda: 3, params={})

    @node(inject_ctx=True)
    def collect(ctx: Context, /, *, values: list[Any]) -> list[Any]:
        return values

    graph = collect.partial(values=auto(["value", custom_path, custom_node]))
    with pytest.raises(TypeError, match="CustomPath"):
        graph(ctx)
    remove = ctx.effect(
        lambda: evaluators.register(
            ctx.scope, {CustomPath: defaults[str], CustomNode: defaults[Node]}
        )
    )
    assert graph(ctx) == [7, 7, 3]
    remove()
    with pytest.raises(TypeError, match="CustomNode"):
        eval_tree(ctx, custom_node)
    ctx.dispose()


def test_integer_evaluator_does_not_evaluate_booleans(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = Context()
    ctx.effect(
        lambda: ctx.get("$.eval.handlers").register(
            ctx.scope, {int: lambda _ctx, values: [value + 1 for value in values]}
        )
    )
    assert eval_tree(ctx, [1]) == [2]
    with pytest.raises(TypeError, match="bool"):
        eval_tree(ctx, [1, True])
    ctx.dispose()


@pytest.mark.parametrize("target", ["node", "layer", "eval_tree"])
@pytest.mark.parametrize("dynamic", [False, True])
async def test_auto_reconstructs_containers_and_preserves_evaluator_results(
    target: str, dynamic: bool
) -> None:
    declaration = {"value": leaf()}
    ctx = Context()
    ctx.declare(declaration)
    ctx.set("value", 7)
    marker = object()
    ctx.effect(
        lambda: ctx.get("$.eval.handlers").register(
            ctx.scope,
            {object: lambda ctx, values: values, int: lambda ctx, values: values},
        )
    )
    payload = {
        "plain": [{"marker": marker}, [], {}],
        "tuple": ([1, 2],),
        "value": "value" if dynamic else 7,
    }

    @node(inject_ctx=True)
    def identity(ctx: Context, /, *, value: Any) -> Any:
        return value

    @node(inject_ctx=True)
    def capture(ctx: Context, /, *, wrapped: Node, value: Any) -> Any:
        return value

    if target == "node":
        call = identity.partial(value=auto(payload))
    elif target == "layer":
        call = wrap(
            capture.partial(value=auto(payload)), identity.partial(value=auto(None))
        )
    else:

        def call(ctx):
            return eval_tree(ctx, payload)

    first = await await_result(call(ctx))
    second = await await_result(call(ctx))
    assert first is not second
    for result in (first, second):
        assert result is not payload
        assert result["plain"] is not payload["plain"]
        for original, rebuilt in zip(payload["plain"], result["plain"], strict=True):
            assert rebuilt is not original
        assert result["plain"][0]["marker"] is marker
        assert result["tuple"] is not payload["tuple"]
        assert result["tuple"][0] is not payload["tuple"][0]
        assert result["value"] == 7
    first["plain"].append(3)
    assert len(payload["plain"]) == len(second["plain"]) == 3
    ctx.dispose()


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_auto_and_non_auto_parameters_have_binding_driven_identity(
    asynchronous: bool,
) -> None:
    @node(inject_ctx=True)
    def identity(ctx: Context, /, *, evaluated: Any, raw: Any) -> Any:
        return evaluated, raw

    @node(inject_ctx=True)
    async def async_identity(ctx: Context, /, *, evaluated: Any, raw: Any) -> Any:
        return evaluated, raw

    ctx = Context()
    marker = object()
    ctx.declare({"marker": leaf()})
    ctx.set("marker", marker)
    payload = ["marker"]
    factory = async_identity if asynchronous else identity
    evaluated, raw = await await_result(
        factory.partial(evaluated=auto(payload), raw=payload)(ctx)
    )
    assert evaluated is not payload
    assert evaluated[0] is marker
    assert raw is payload
    evaluated, raw = await await_result(
        factory.partial(evaluated=auto("marker"), raw=marker)(ctx)
    )
    assert evaluated is raw is marker
    ctx.dispose()


def test_auto_flattens_custom_container_once_and_keeps_parameter_bindings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    class Box:
        def __init__(self, value: Any):
            self.value = value

    calls = 0
    derived = []

    def flatten(box):
        nonlocal calls
        calls += 1
        derived.append(element.partial(other=2))
        return (iter((box.value,)), TreeAux())

    rules = TreeRules(
        {Box: TreeHandler(flatten, lambda children, aux: Box(next(iter(children))))}
    )

    @node(inject_ctx=True)
    def identity(ctx: Context, /, *, value: Any, other: int) -> Any:
        return (value, other)

    @node(inject_ctx=True)
    def capture(ctx: Context, /, *, wrapped: Node, value: Any, other: int) -> Any:
        return (value, other)

    marker = object()
    box = Box("marker")
    if "node" == "node":
        element = graph = identity.partial(value=auto(box), other=1)
    else:
        element = capture.partial(value=auto(box), other=1)
        graph = wrap(element, identity.partial(value=auto(None), other=0))
    ctx = Context()
    ctx.declare({"marker": leaf()})
    ctx.set("marker", marker)
    ctx.effect(lambda: ctx.get("$.tree.data.rules").register(ctx.scope, rules))
    (result, other) = graph(ctx)
    assert calls == 1
    assert result is not box
    assert result.value is marker
    assert other == 1
    assert element.get("other") == 1
    assert derived[0].get("other") == 2
    ctx.dispose()


def test_layer_reentry_evaluates_current_auto_container_each_time() -> None:
    declaration = {"value": leaf()}
    payload = [node(lambda: 1)]

    @node(inject_ctx=True)
    def read(ctx: Context, /, *, values: list[int]) -> list[int]:
        return values

    @node(inject_ctx=True)
    def repeat(ctx: Context, /, *, wrapped: Node) -> Any:
        first = wrapped(ctx)
        payload.append("value")
        ctx.set("value", 3)
        return (first, wrapped(ctx))

    ctx = Context()
    ctx.declare(declaration)
    ctx.set("value", 2)
    graph = wrap(repeat.partial(), read.partial(values=auto(payload)))
    assert graph(ctx) == ([1], [1, 3])
    assert graph(ctx) == ([1, 3], [1, 3, 3])
    ctx.dispose()


def test_short_circuiting_layer_does_not_traverse_auto_parameters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Box:
        pass

    def flatten(box):
        raise AssertionError("Auto traversal was short-circuited")

    rules = TreeRules({Box: TreeHandler(flatten, lambda children, aux: Box())})

    @node(inject_ctx=True)
    def identity(ctx: Context, /, *, value: Any) -> Any:
        return value

    @node(inject_ctx=True)
    def stop(ctx: Context, /, *, wrapped: Node) -> int:
        return 12

    ctx = Context()
    ctx.effect(lambda: ctx.get("$.tree.data.rules").register(ctx.scope, rules))
    assert wrap(stop.partial(), identity.partial(value=auto(Box())))(ctx) == 12
    ctx.dispose()


@pytest.mark.parametrize("invalid", [1, False, None, object()])
def test_auto_preflights_all_evaluator_types_before_starting_children(invalid):
    root = Context()
    calls = []
    child = node(lambda: calls.append("started"))
    graph = node(lambda first, second: None).auto_partial(
        first=child, second={"nested": [invalid]}
    )
    with pytest.raises(TypeError, match="No evaluator registered.*index 1"):
        graph(root)
    assert calls == []
    assert not root.children
    root.dispose()


def test_auto_strings_are_paths_only_in_expression_positions():
    root = Context()
    root.declare({"first": leaf(), "second": leaf()})
    root.set("first", "second")
    root.set("second", 42)
    echo = node(lambda value: value)
    assert echo.partial(value="first")(root) == "first"
    assert echo.auto_partial(value="first")(root) == "second"
    assert eval_tree(root, {"first": ["first", node(lambda: "first")]}) == {
        "first": ["second", "first"]
    }
    root.dispose()

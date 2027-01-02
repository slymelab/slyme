# Core API

## Value-producing and effectful Nodes

```python
from slyme.context import Context, Scope, ScopedCompose, leaf
from slyme.node import Node, node, sequential_exec, wrap


R = {
    "input": {
        "value": leaf(),
    },
    "state": {"counter": leaf()},
    "output": {"result": leaf()},
    "request": {"id": leaf(mode="register")},
    "tools": leaf(mode="register"),
}


@node(inject_ctx=True)
def calculate(ctx, *, value: float, scale: float = 1.0) -> float:
    return value * scale


@node(inject_ctx=True)
def increment(ctx, *, counter: str) -> None:
    ctx.set(counter, ctx.get(counter) + 1)


@node(inject_ctx=True)
def execute(
    ctx,
    *,
    derived: float,
    children: tuple[Node, ...],
    output: str,
) -> float:
    sequential_exec(ctx, children)
    ctx.set(output, derived)
    return derived
```

`partial(**params)` accepts keyword bindings without inspecting function signatures. Node execution passes bindings by keyword, plus positional Context only with inject_ctx=True; Python handles defaults, variadic parameters, and argument errors. Wrap a bound parameter tree in `auto(...)` to evaluate string paths and value-producing Nodes; every leaf requires an exact-type evaluator; omit auto when the function needs the object itself.

An Auto path reads the supplied Context. Every Auto child Node runs in an owned child Context with a distinct `ctx.scope.fork()`. Slyme disposes that child, including its effects, before parent execution continues. Call a child explicitly with `ctx`, or use `sequential_exec`, when later steps must observe its writes.

`leaf()` defaults to `mode="assign"`: `set()` and `delete()` modify data in place and return `None`. Declare `mode="register"` for `register()`, which returns an exact early disposer and is removed automatically with its owning Context. Each mode rejects the other mode's writes. `declare()` also returns an owned early disposer. A Node returns an immediate value or an awaitable completion.

## Context lifetime, Scope visibility, and Compose

```python
class ValueLayer(dict):
    def register(self, registration, /, value):
        self[registration] = value

        def dispose():
            del self[registration]

        return dispose


root_ctx = Context()
root_ctx.declare(R)
agent_scope = root_ctx.scope.fork(label="agent")
agent_ctx = root_ctx.fork(scope=agent_scope)

remove_request = agent_ctx.register("request.id", "request-1")

tools = ScopedCompose(
    factory=lambda _: ValueLayer(),
    query=lambda compose, scope: tuple(
        value for layer in compose.layers(scope) for value in layer.values()
    ),
)
root_ctx.register("tools", tools)
root_ctx.effect(lambda: tools.register(root_ctx.scope, "read"))
remove_agent = agent_ctx.effect(
    lambda: agent_ctx.get("tools").register(agent_ctx.scope, "shell")
)

assert tools.resolve(agent_ctx.scope) == ("shell", "read")
assert len(tools) == 2

remove_agent()
remove_request()
agent_ctx.dispose()
root_ctx.dispose()
```

Context reads expand each target's ordered Identity list, then its single Scope parent, deduplicating by first occurrence. `ScopeBinding((local, shared, fallback))` writes only to `local`; `local=True` reads only that first Identity. `Identity.blocked` stops lookup after that Identity; `ScopeBinding.blocked` stops parent fallback after the entire list, even for empty or repeated Identities. `ScopeBinding()` creates a private first Identity. `ctx.derive(bindings={path: binding})` configures a new owned child; binding values accept ScopeBinding, Identity, or Iterable[Identity]; non-ScopeBinding values are passed to `ScopeBinding(...)`. `ScopeBinding` accepts a single Identity or an iterable of Identities; its `identities` attribute is always a tuple, deduplicated by object identity in first-occurrence order and truncated after the first blocked Identity. Equality compares this normalized tuple and the binding’s `blocked` flag. ScopeBinding objects are immutable and nonempty. `binding.identity` is the write Identity, stored at construction from `binding.identities[0]`; only `identities` and `blocked` are constructor inputs. `ctx.fork()` shares `ctx.scope`; `ctx.derive()` creates a child Scope. Use `ctx.fork(scope=scope.fork())` for another visibility parent within the root Scope tree. Unselected fields inherit from that parent, not the providers of imported identities. `Context.register()` rejects an existing value only at the first Identity. Contexts sharing that Identity share the same slot within this field and application root. No Context CRUD method accepts a separate `scope=` argument.

`Compose` is a protocol for `register` and `resolve`. Choose `ScopedCompose` for one layer per active Identity. Its `factory(init)` receives a `ScopedLayerInit` with the write Identity in `init.identity`. The layer receives a `ScopedRegistration` with the original Scope and binding. Use `identities(scope)` for the lookup route including empty slots, `layer(identity)` for direct lookup and `layers(scope)` for a single pass over live layers. Without a Scope, `identities()` and `layers()` enumerate active layers only. Use `ctx.identities(path, scope=None, local=False)` to inspect the corresponding route for a declared leaf.

Choose `SharedCompose` for a single layer: `factory(init)` receives a `ComposeLayerInit`, `register(...)` takes no Scope, and the read-only `layer` property is `None` while empty. A factory accepting `ComposeLayerInit` works with both implementations because `ScopedLayerInit` extends it. Both implementations accept a layer with synchronous `register(registration, /, *args, **kwargs)` taking the base `ComposeRegistration` token and returning an exact synchronous disposer. Register through the Compose, not directly on a layer. It calls each disposer at most once and removes the layer after its final registration. Keep cross-layer validation outside the layer. Metadata and registration options belong to the application layer's interface.

Both constructors require `factory` and `query`. `compose.resolve(*args, **kwargs)` calls `query(compose, *args, **kwargs)` without reserving any keywords. The query chooses whether to accept a Scope or a `local` option.

Root Contexts install `TreeLayer` and `TypeLayer` compositions from `slyme.context.default`. Their static `merge()` methods produce snapshots. Within one Identity, the same exact class cannot be registered twice; after withdrawal it can be registered again. Child layers can override inherited handlers without modifying the parent.

Create an application root with `Context(scope=optional_scope)`, declare paths with `ctx.declare(R)`, then assign each value with `ctx.set(path, value)`. Pass only nested dicts to `declare`. Use `leaf()` for fields and the optional empty key `""` with `slyme.context.container(metadata=...)` for container metadata. Every path must belong to the application store. A child has one `parent`, shares its store, and owns a distinct Lifecycle attached to its parent's Lifecycle. Use `ctx.entry_def(path)` for a live read-only `EntryDef` without a path. Iterate `for path, entry in ctx.entry_defs.items()` over a read-only snapshot of all declarations, including containers and unset leaves. `ctx.fork()` shares `ctx.scope`; pass a Scope explicitly when visibility should differ. `Scope.fork()` creates a single-parent child. Use `Scope(label="child", parent=parent)` for single-parent visibility and per-target Identity lists to import selected storage from other sources; `ctx.root` owns the application data store and lifetime subtree. A declared container always exists and `get()` returns its live ContextView, even when empty. Only leaf values are filtered by `local` or replaced by `default`. `keys()` and `to_dict()` preserve empty containers; `flatten()` returns the exact visible path-to-value leaf mapping. Neither copies stored values.

Normal Context operations check the caller's lifecycle state, not a state shared by the store. Disposal forbids new mutations throughout the owned subtree, but allows reads until each Context finishes releasing. Exact registration disposers and Scope release remain available during cleanup. Another active Context can still modify shared data. Application cleanup belongs in `ctx.effect()`; Lifecycle, not overridden Context methods, traverses child disposal. Iterators and finalizers must not modify the same store during a mutation.

## Effects and disposal

`ctx.effect(setup)` owns one setup and its cleanup. A synchronous setup runs immediately and returns an early disposer. If setup returns an awaitable, `effect()` returns an awaitable resolving to that disposer; use `await await_result(ctx.effect(setup))` when either form is possible. Async setup is owned before it starts: owner disposal waits for it and then runs its cleanup, even if its caller never awaited registration. Await setup before using the resource it acquires. Setup remains responsible for undoing partial acquisition if it raises before returning cleanup.

A parent strongly owns its child Contexts. Each Context processes directly owned effects and child Contexts in last-in-first-out order, recursively. `dispose()` runs synchronous cleanup immediately and returns `None` when complete, or an awaitable for the unfinished asynchronous cleanup. Use `await await_result(ctx.dispose())` for either case, importing `await_result` from `slyme.execution`. An async continuation is not scheduled until awaited; merely discarding it leaves disposal unfinished. Once scheduled, its task survives waiter cancellation. Early effect disposers follow the same completion protocol. Cleanup continues after failure, then raises an exception group containing only failures in cleanup execution order; repeated calls share the completion and reproduce its terminal failure without repeating cleanup. A disposed Context rejects further data and lifecycle operations.

Effect setup and cleanup must not reenter disposal of themselves, their owning Context, or an ancestor, or wait for disposal that includes them. Lifecycle does not check for reentry or wait cycles.

Use `ctx.effect(lambda: ctx.get(path).register(target_scope, value))` when a `ScopedCompose` stored at `path` should receive a lifecycle-owned contribution. `ctx.get(path)` selects the Compose through the Context's bound Scope; `target_scope` explicitly selects where to store the contribution. The calling Context owns cleanup regardless of the target Scope. Direct `compose.register(scope, value)` remains available when the caller will manage its returned disposer itself. Use `ctx.bind(path, binding)` to rebind one scoped leaf and `compose.bind(scope, binding)` to select contribution layers. The `bindings` mapping on construction, `fork()` and `derive()` accepts only path keys. Pass `None` to remove a local binding. Routes belong to the Scope, not the Context that sets them. For a scoped Context registration, withdraw it before unbinding or changing its first Identity on the writing Scope, including via `fork(bindings=...)`. The writer can change fallback Identities and `blocked`; other Scopes can switch away from the shared Identity. Existing contributions stay at their original Identity.

## Higher-order Nodes

```python
@node(inject_ctx=True)
def trace(ctx, *, wrapped: Node, name: str):
    print(name, "start")
    try:
        return wrapped(ctx)
    finally:
        print(name, "end")
```

A `inject_ctx=True` higher-order Node receives Context and an explicit keyword `wrapped`. Assemble with `wrap(layer, task)` after binding target arguments. This example and the `execute` function above assume synchronous children. For mixed children, use `async def` and `await await_result(...)` before inspecting results, executing following statements, or leaving `try/finally`; see [async.md](async.md).

## Assembly and execution

```python
from slyme.node import auto, wrap

root = wrap(
    trace.partial(name="execute"),
    execute.partial(
        derived=auto(calculate.partial(value=auto("input.value"), scale=2.0)),
        children=(increment.partial(counter="state.counter"),),
        output="output.result",
    ),
)

ctx = Context()
ctx.declare(R)
ctx.set("input.value", 3.0)
ctx.set("state.counter", 0)
result = root(ctx)
assert ctx.get("output.result") == result
```

Node bindings are read-only. Read them with `root.get(name)` or `root.params`; derive a new Node with `root.partial(**params)`. Later bindings win, and call-time keywords override them for one execution. `partial` and `replace` preserve referenced values; configuration mappings are shallow read-only snapshots. `wrap` constructs explicit nested Node bindings. Copy application containers explicitly when independent contents are required.

Use named child parameters for stable roles and Python sequences or mappings for extensible physical composition. Use `sequential(...)` for a plain declarative pipeline and a custom higher-order Node when execution semantics differ.

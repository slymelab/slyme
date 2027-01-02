# Dependency Injection

Slyme binds build parameters by keyword and optionally evaluates their values with the runtime `Context`.

## Explicit bindings

Node objects store only supplied keyword bindings. Function signatures and annotations are not inspected; `auto(tree)` marks a binding for evaluation. Ordinary values, including unmarked strings and Nodes, pass through unchanged.

At execution, keyword overrides replace saved bindings for that call without mutating them. Defaults and argument errors belong to Python's actual function call. Use `replace(params=...)` to derive a Node without a particular binding. Native defaults then apply to that new object; defaults are not implicitly stored or Auto-evaluated.

## Call-time evaluation

For each call, Slyme:

1. shallowly merges saved bindings with invocation keyword overrides;
2. separates explicit Auto wrappers from ordinary values;
3. flattens Auto parameters according to Tree rules;
4. batches leaves by evaluator type;
5. resolves them with the supplied Context, reconstructs Auto containers, and invokes the user function, passing non-Auto values directly.

`str` evaluators call `ctx.get(path)` for each path in batch order, preserving leaf identities and container views. `Node` evaluators call value-producing child Nodes, giving each an owned child Context bound to a distinct child Scope. Synchronous tree evaluation runs child Nodes in evaluation order. Asynchronous tree evaluation schedules child evaluations as tasks; asynchronous children may overlap at suspension points, while each synchronous child runs inline on the event-loop thread until it returns. Their Scope-local writes remain isolated in either mode. Additional realization types are contributed to the `ScopedCompose` at `$.eval.handlers` through `ctx.effect()`, using the intended Scope. See [Tree rules](./tree-in-slyme.md).

`eval_tree(ctx, tree)` implements Auto. Every leaf must match an exact-type evaluator or a `TypeError` is raised before any batch starts. Containers are rebuilt; results retain identity and are not recursively evaluated.

## Evaluation timing

Each Node call takes a shallow snapshot of its parameter bindings. Auto traversal and evaluation occur immediately before its user function is invoked. A higher-order Node that calls `wrapped(ctx)` repeatedly triggers a fresh traversal each time, observing in-place changes to Auto containers and current Context values; `partial` and `replace` create new Nodes and leave the original Node and any existing composition unchanged. A short-circuiting outer Node does not traverse or evaluate the wrapped Node's Auto parameters.

An Auto child may return a derived value, but Slyme disposes its Context and registered effects before parent execution continues. Asynchronous child execution or cleanup makes the enclosing call awaitable; cancellation also waits for child cleanup. If a higher-order Node explicitly invokes children with its own Context, read a later value through its path after those calls instead of relying on the earlier Auto value.

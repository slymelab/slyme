# Context

`Context` combines a declared mutable data view with lifetime ownership. Each Context has at most one parent and is bound to one immutable `Scope`. The store holds one entry per declared path. By default the entry routes values by Scope; a shared field has one slot for the whole store. Reads follow the bound Scope's explicit lookup order by default, while writes change the identity bound to that exact Scope.

Context owns the parent/child tree and delegates effects and disposal to its Lifecycle. The store owns declarations, data and Scope usage across this root.

Normal Context access checks its Lifecycle before delegating. During disposal, reads remain allowed until that Context finishes releasing, but writes, declarations, effects, and child creation are forbidden. Internal withdrawal and Scope release use exact ownership records and remain allowed during cleanup. The shared store does not adopt one caller's lifecycle state: other active Contexts may continue using it.

Each scoped field records an immutable `ScopeBinding` for each participating Scope. It selects an `Identity` and a local inheritance barrier; the Identity defines its own shared barrier. Mutable data records hold the current value, registration token, and retaining Scopes. The scoped leaf owns these records; writes do not expose them. Context storage is independent of Compose, which manages reversible registrations in application-defined layers.

The store routes each path to its entry. A leaf checks its write mode and rejects registration over an existing local value. Each registration has a unique token recording its writing Scope. Withdrawal removes only that registration, never a replacement. Lifecycle runs cleanup once, whether triggered by an early disposer or by Context disposal.

Scoped reads visit the Scope parent chain, skip unbound Scopes, and select the first value or inheritance barrier. They do not create bindings or cache their results, so later writes and removals are visible on the next read.

A Context tree and its mutable store and Compose objects are single-thread-owned. Synchronous workflows use them on that thread; asynchronous workflows use them on one event loop. This is a usage requirement rather than a runtime thread-identity check. Worker threads and processes should receive ordinary values and return results for Context mutation on the owner thread.

## Declarations and paths {#paths}

Each root Context manages its own internal store. Import `leaf` and `container` from `slyme.context` to build declarations, then use Context to declare and inspect paths. Calling `ctx.declare(dict)` on any child extends the same store immediately, including for existing siblings. The caller's Lifecycle owns the declaration. Disposing that child or calling the returned disposer withdraws only its contribution.

A **key** is a single non-empty string without dots. A **path** joins keys with dots, as in `"user.name"`. The empty path `""` denotes the root. Empty segments inside a path are invalid. Paths are ordinary strings, not handles; `ctx.get(path)` returns `Any`. Annotate the receiving variable when needed. The store checks roles, modes, storage policies and metadata, not the runtime type of a value.

```python
from slyme.context import Context, container, leaf

ctx = Context()
remove = ctx.declare(
    {
        "user": {
            "": container(),
            "name": leaf(),
            "age": leaf(),
        }
    }
)
path = "user.name"
entry = ctx.entry_def(path, role="leaf")
assert entry.alive and not ctx.exists(path)
ctx.set(path, "Ada")
name: str = ctx.get(path)
assert ctx.keys("user") == ("name",)
assert ctx.flatten("user") == {"user.name": "Ada"}
assert ctx.to_dict("user") == {"name": "Ada"}
remove()
assert not entry.alive
ctx.dispose()
```

A nested dict declares a container. Its optional empty key holds `container(...)` for the container itself, including at the root. Other keys must contain nested dicts or `leaf(...)`. Declaration dicts are inputs, not live definitions; the store neither mutates them nor tracks their identity. They can be prepared before a Context exists. Separate roots can reuse a declaration dict without sharing storage.

The first declaration creates an entry. Each entry holds its own definition (declarations, configuration and metadata). A container holds children by key; a leaf holds scoped or shared storage. The root container is the entry at the empty path. Its descendants are the same entries that the store indexes by full path. Exact leaf reads do not split paths, traverse the tree or create bindings. `keys(path)` lists **direct child keys** in declaration order: all containers and leaves with a visible value. `to_dict(path)` preserves container structure; `flatten(path)` returns absolute string paths. A dict-valued leaf remains one value.

Use `DeclarationTree` to annotate a nested dict passed to `ctx.declare()`. Each `leaf()` or `container()` returns one `Declaration`.

Use a static type checker to verify the types of paths, declaration keys and values. Before registering any paths, the store checks for dots in keys and for misplaced leaf or container declarations. Compatible declarations share an entry and its data. A conflict rolls back only this attempt. Withdrawal runs in reverse order and removes data and saved bindings only when the last owner leaves. The root remains declared until the root Context is disposed. Re-declaring a withdrawn path creates a fresh entry; the old definition never follows its replacement.

### Metadata

`ctx.entry_def(path)` returns the entry’s read-only `EntryDef` directly. `ctx.entry_defs` returns a read-only `Mapping[str, EntryDef]` in declaration order, including the root, containers and unset leaves. The snapshot fixes the path–definition pairs, but each definition stays live. It exposes `config`, `metadata` and `alive`, not the path or stored values.

Holding an `EntryDef` does not keep the Context, its store or runtime values alive. Its `alive` flag tracks declarations, not garbage collection. If the Context is collected without disposal, a retained definition remains readable. Dispose the root Context explicitly to invalidate all remaining definitions.

```python
ctx = Context()
ctx.declare({"user": {"name": leaf()}})
entry = ctx.entry_def("user.name")
metadata = entry.metadata
for path, entry in ctx.entry_defs.items():
    print(path, entry.metadata)
ctx.dispose()
```

`entry.config` returns the earliest active declaration's original configuration without merging. `entry.metadata` lazily builds and caches a read-only snapshot of current representatives. Ownership-only changes reuse the snapshot; visible key or representative identity changes invalidate it. Previously obtained snapshots remain unchanged. After the final declaration is withdrawn, `alive` is false and config or metadata access raises `LookupError`; previously obtained metadata snapshots remain readable and unchanged. Resolving a missing path raises `KeyError`; redeclaring it creates a new entry.

Both `leaf(metadata=...)` and `container(metadata=...)` accept a mapping from string keys to `Metadata` instances. Use application-qualified keys such as `cli.option` or `docs.description`. Metadata does not change a path's leaf/container role or write mode.

`Metadata` is a frozen dataclass with an explicit `equals(other) -> bool` method. The default compares object identity. The store accepts identical objects without calling `equals`; for distinct objects at the same key, it calls the current representative's `equals(incoming)` once. Python `__eq__` and dataclass equality are not used. Override `equals` to accept equivalent content:

```python
from dataclasses import dataclass
from slyme.context import Context, Metadata, leaf


@dataclass(frozen=True)
class Description(Metadata):
    text: str

    def equals(self, other: Metadata) -> bool:
        return type(other) is Description and self.text == other.text


first = Description("Prompt text")
second = Description("Prompt text")
ctx = Context()
remove_first = ctx.declare({"prompt": leaf(metadata={"docs.description": first})})
remove_second = ctx.declare({"prompt": leaf(metadata={"docs.description": second})})
entry = ctx.entry_def("prompt")
snapshot = entry.metadata
assert snapshot["docs.description"] is first
remove_first()
assert entry.metadata["docs.description"] is second
assert snapshot["docs.description"] is first
remove_second()
ctx.dispose()
```

Comparisons must be synchronous, pure and stable, and define an equivalence relation: reflexive, symmetric and transitive. Equivalent objects must be interchangeable for consumers. Compare only immutable input data, without accessing the store or external state. The store trusts this contract; it does not perform reverse comparisons or compare every pair. False means a declaration conflict; a raised exception also fails registration. An entry validates and records metadata in one pass. Failure removes partial contributions and may invalidate the snapshot cache; previously obtained snapshots remain unchanged, and a later path failure withdraws that declaration's earlier registrations.

Different metadata keys coexist. Each key retains the original objects supplied by its active declarations. The earliest active declaration supplies the representative; withdrawing it selects the next original without comparison or cloning. Repeated registrations of the same object still have independent owners. Withdrawal, rollback and config reads never call `equals`. Registration and withdrawal update ownership only for the incoming declaration's keys and invalidate the metadata cache when necessary. For one entry with k contributed keys, bookkeeping costs O(k), plus custom `equals` costs on registration; an invalidated snapshot costs O(m) to rebuild for m visible keys, while cached reads cost O(1). A whole store operation also involves path traversal and final-withdrawal data cleanup. No stable representative identity is promised across withdrawals of equivalent distinct objects. `EntryDef` and the metadata key identify the live marker position.

`Declaration` copies and freezes the input metadata mapping; items retain their identities. Entries expose independently cached read-only snapshots. Frozen dataclasses prevent attribute reassignment, not mutation of nested lists or dicts; implementations must keep their payloads immutable. Python and JS use the same string keys, declaration ownership, identity shortcut and explicit `equals` protocol. Leaf/container configurations use fixed `equals` rules with no custom merge extension; business annotations belong in Metadata.

## Read and write

```python
from slyme.context import Context, DeclarationTree, Scope, leaf

R: DeclarationTree = {
    "user": {"name": leaf(), "age": leaf()},
    "status": leaf(),
    "settings": leaf(),
}

ctx = Context()
ctx.declare(R)
ctx.set("user.name", "Ada")
ctx.set("user.age", 36)
ctx.set("status", "active")

assert ctx.get("user.name") == "Ada"
assert ctx.exists("user.age")
assert {name: ctx.get(f"user.{name}") for name in ("name", "age")} == {
    "name": "Ada",
    "age": 36,
}
```

`Context(*, parent=None, scope=None, bindings=None, dispose_mode="sequential")` establishes ownership and visibility. A root creates its store and installs independent framework configuration under `$`; a child shares its parent's store without reinstalling defaults. `root` is a fixed field, pointing to itself for a root and to the same application root for every child. Context attribute bindings cannot be reassigned, while declared data remains mutable. Call `declare()` to add paths, then `set()` to assign values. Every data access requires a declared path, including reads with a default and `exists()` checks. `set()` accepts only `assign` fields.

Prepare declaration dicts independently. Roots receiving the same input never share entries. Existing children see new declarations immediately:

```python
declaration: DeclarationTree = {"core": {"ready": leaf()}}
ctx = Context()
remove_core = ctx.declare(declaration)

child = ctx.fork()
plugin_declaration: DeclarationTree = {"plugin": {"enabled": leaf()}}
remove_plugin = ctx.declare(plugin_declaration)
assert child.parent is ctx
assert child.scope is ctx.scope

child.set("plugin.enabled", True)
assert child.entry_def("plugin.enabled") is ctx.entry_def("plugin.enabled")
```

A declaration fragment is not a plugin's private lookup space. A plugin that uses paths declared elsewhere resolves them through Context:

```python
ready = ctx.entry_def("core.ready")
metadata = ctx.entry_def("core.ready").metadata

remove_plugin()
remove_core()
```

The calling Context owns declaration cleanup as an effect. `ctx.declare()` also returns an early disposer. Cleanup continues after individual failures and reports grouped errors. Repeated calls reproduce the result without repeating cleanup. A failed declaration or assignment does not dispose the Context.

`set` accepts only paths declared as leaves. `keys`, `to_dict` and `flatten` accept only paths declared as containers. `get`, `exists`, and `delete` accept either role. Deleting a container removes local and shared descendant assignments, not its store declarations or inherited values.

### Store-wide leaves

`scoped=True` is the default. With `scoped=False`, each store has one slot per
live leaf, independent of Scope. This works with either write mode.
Two stores do not share values even if they use the same declaration dict or Scope.

```python
from slyme.context import Context, leaf

root = Context()
root.declare(
    {
        "status": leaf(scoped=False),
        "service": leaf(mode="register", scoped=False),
    }
)
owner, reader = root.derive(), root.derive()
owner.set("status", "ready")
owner.register("service", str)
assert reader.get("service", local=True) is str
assert reader.binding("status") is owner.binding("status")
owner.dispose()
assert not reader.exists("service")
assert reader.get("status") == "ready"
root.dispose()
```

Declaring a shared leaf creates one fixed `ScopeBinding`. Every Scope sees the
same object through `binding()`, even before the first write and after deletion.
Both binding and unbinding a shared path raise `ContextPathError`. If the initial
`bindings` mapping includes a shared path, construction fails before any binding changes.

Shared values appear in `local=True` reads, views and enumeration. Any active
Context sharing the store can overwrite or delete a shared assignment, including
through container deletion. An occupied shared registration cannot be shadowed.
Withdrawing the final declaration or disposing the root Context clears the slot.

### Framework configuration

`context/default.py` installs register-mode `ScopedCompose` providers at the root for Tree traversal, evaluation, and inspection. Use `ctx.get("$.tree.data.rules")` for traversal and `ctx.get("$.eval.handlers")` for evaluation. See [Inspection](../slyme-in-depth/inspection.md) for `$.inspection.tree_rules`. Root lifetime owns these values and their default contributions; there is no mutable process-global registry.

The three built-in paths use `leaf(mode="register", scoped=False)`.
The store shares the provider instance, not the visibility of its contributions.
To isolate contributions without replacing the provider, create a child with
`child = ctx.derive()`, then call `ctx.get(path).bind(child.scope, ScopeBinding(blocked=True))`.
Do not bind the path itself. See [Tree rules](../slyme-in-depth/tree-in-slyme.md).

### Root container

While Context is readable, `ctx.get("")` returns its live root `ContextView` and `ctx.exists("")` is true, including when no values are visible. `ctx.keys("")` and `ctx.to_dict("")` are equivalent to their argument-free forms. A fresh root includes `$` in `keys()`, `to_dict()`, and `flatten()`; these methods do not hide framework fields. All declared containers follow the same existence rule as the root.

```python
from slyme.context import Context, leaf

root_ctx = Context()
root_ctx.declare({"value": leaf()})
root_ctx.set("value", 1)
child_ctx = root_ctx.fork(scope=root_ctx.scope.fork())
root_view = child_ctx.get("")
child_ctx.set("value", 2)
assert root_view.get("value") == 2

child_ctx.delete("value")
assert root_view.to_dict(local=True) == {"$": root_ctx.get("$").to_dict()}
assert root_view.get("value") == 1
assert root_ctx.get("value") == 1
root_ctx.dispose()
```

`delete("")` rejects the register-mode framework descendants before deleting any values. Delete an assign-only business subtree instead. Container deletion preserves declarations, inherited values, isolation barriers, and effects. Root assignment through `set` or `register` is rejected because the root is a container.

### Single-path operations

`entry_def(path)`, `set(path, value)`, `delete(path)` and `register(path, value)`
each take one path. For multiple paths, call them in a loop. Each registration
has its own early disposer. A later failure does not undo earlier calls.
Deleting one container still checks every descendant's mode before removing values.

The store fixes every actively declared path as exactly one leaf or container for the application. Context data cannot change that role: deleting a value does not turn its path into a container, and deleting a container's local values does not make its path writable as a leaf. Applications may extend the store with new paths, but a definition cannot change while any matching declaration remains active. A container lookup uses the path index without reading descendants. Only requests for its contents need to traverse its children.

A user mapping remains an atomic leaf. A deeper path belongs to a store-defined container rather than creating runtime structure:

```python
ctx = Context()
ctx.declare({"settings": leaf(), "user": {"name": leaf()}})
ctx.set("settings", {"theme": "dark"})  # one mapping-valued leaf
ctx.set("user.name", "Ada")  # a structural branch and leaf
```

For scoped fields, `local=True` inspects only the first Identity bound to `ctx.scope`. The default is the effective view across the current Scope and its parent chain. Context CRUD never accepts a separate Scope argument; use a Context bound to the target Scope when data must be read or written elsewhere.

## Context lifetime and Scope lookup {#scope}

`Context.fork()` and `Context.derive()` create base `Context` instances;
`Scope.fork()` creates a base `Scope`. Use facets and composition for business
extensions rather than relying on these methods to propagate subclasses.

Context parentage determines lifecycle ownership and the shared store.
Scope parentage determines visibility. These are independent: disposing a Context
closes its owned children, not every Context that uses its Scope.

- `ctx.fork()` creates an owned child sharing `ctx.scope`.
- `ctx.fork(scope=scope)` selects an existing Scope.
- `ctx.derive()` creates an owned child with a new Scope inheriting `ctx.scope`.
- `ctx.fork(scope=scope.fork())` chooses another visibility parent.
- `ctx.fork(scope=ctx.root.scope.fork())` starts another branch under the root
  Scope. It still inherits root data and defaults, but not values local to
  other branches.

For both `Context(parent=ctx, scope=...)` and `ctx.fork(scope=...)`, the supplied
Scope must be `ctx.root.scope` or a descendant, not necessarily a descendant of
`ctx.scope`. An unrelated `Scope()` raises `ValueError`. For independent data
and defaults, create a separate root `Context()`.

`Scope(*, label=None, parent=None)` is immutable and has at most one parent.
`scope.fork(label=...)` creates a child. `scope.find(label)` searches from the
current Scope to its root and raises `LookupError` when absent; pass a second
argument for an explicit fallback, including `None`. `scope.find_all(label)`
returns all matches in that order. Labels use equality, need not be unique or
hashable, and do not determine Scope identity. Separate Context roots never
share Context data, even if they use the same Scope or Identity objects.

### Explicit storage routes

`Identity(label=None, blocked=False)` names a storage slot within one Context
field or one `ScopedCompose`. Sharing requires the same Identity object, not an equal
label. `ScopeBinding(identities=(...), blocked=False)` gives an ordered, nonempty
tuple of Identities for that target:

1. Writes, deletes, and registrations target **only the first Identity**.
2. Reads inspect each Identity in order, then continue through the parent Scope.
   The first occurrence of an Identity wins; repeated occurrences are skipped.
3. `Identity.blocked` stops lookup immediately after that Identity.
   `ScopeBinding.blocked` stops parent lookup after the binding's list.
   Barriers apply even when data is absent or an Identity has already appeared.
4. `local=True` inspects only the current Scope's **first Identity**, including
   data written through other Scopes sharing that same slot. It excludes imports
   and parent fallback.

`ScopeBinding(shared)` is shorthand for `ScopeBinding((shared,))`;
Lists and generators are also accepted, including directly as `bindings` values.
The iterable is consumed once, stopping at the first blocked Identity.
`binding.identities` is always a tuple, and `binding.identity` is its write target.
Construction removes repeated Identities in first-occurrence order and discards
everything after the first blocked Identity. Bindings compare by this normalized
sequence and their `blocked` flag; the original input sequence is not retained.
`ScopeBinding()` creates one private, unblocked Identity. The object is immutable,
but a Scope can replace its binding. A first write on an unbound Scope
creates a private binding. Reads do not create bindings or storage.

Use `ctx.binding(path, scope=None)` for a declared leaf (path) and
`compose.binding(scope)` for a `ScopedCompose`. Both return the immutable binding for
that exact Scope or `None`, without searching ancestors or creating storage.
Context defaults to `ctx.scope` and always queries its own store. A binding can
exist before the first write or after the last value or layer has been removed.

`ctx.identities(path, scope=None, *, local=False)` iterates a declared leaf’s
lookup route in order, including Identities with no value. It defaults to
`ctx.scope` but can inspect another Scope, even one with no active Context,
without creating bindings or retaining its data. Shared leaves always yield
their one fixed Identity.

`ctx.bind(path, binding)` changes one scoped leaf on the current Scope.
For a `ScopedCompose`, use `compose.bind(ctx.scope, binding)` to select
contribution layers without replacing a Context value. An Identity alone is shorthand for `ScopeBinding((identity,))`.
Construction, `fork()` and `derive()` accept `bindings={path: binding}`.
Keys must be string paths, not Compose objects. All paths and bindings are
checked before any are applied. If a facet needs specific `ScopedCompose` layers
during construction, create `scope = ctx.scope.fork()`, call
`compose.bind(scope, binding)`, then use `ctx.fork(scope=scope, facet_factory=...)`.
A root declares framework paths, applies the bindings,
then registers the shared defaults before the facet factory runs.
`ctx.derive()` is shorthand for `ctx.fork(scope=ctx.scope.fork())`; use `fork()`
for explicit Scopes. Binding is assignment: neither bind method returns a
disposer. Use `ctx.bind("x", None)` to remove a local
binding and restore parent lookup. All Contexts sharing this Scope and store see
the change; disposing the caller does not undo it. Values do not move. A field
releases an Identity's data when its last retaining Scope drops it. Each target has its own route, so two fields
can deliberately use different precedence:

```python
from slyme.context import Context, Identity, ScopeBinding, leaf

root = Context()
root.declare({"settings": {"timeout": leaf(), "mode": leaf()}})
root.set("settings.timeout", 30)

feature_id = Identity("feature")
feature = root.derive(bindings={"settings.mode": feature_id})
mixin = root.derive()
feature.set("settings.mode", "fast")
mixin.set("settings.timeout", 45)
timeout = root.binding("settings.timeout", mixin.scope)
assert timeout is not None

agent = feature.fork(
    scope=root.scope.fork(),
    bindings={
        "settings.mode": (Identity(), feature_id),
        "settings.timeout": (Identity(), timeout.identity),
    },
)
assert agent.parent is feature  # lifecycle owner
assert agent.scope.parent is root.scope  # visibility parent
assert agent.to_dict("settings") == {"mode": "fast", "timeout": 45}
agent.set("settings.timeout", 60)  # writes its private first slot
assert mixin.get("settings.timeout") == 45
agent.delete("settings.timeout")
assert agent.get("settings.timeout") == 45
agent.bind("settings.timeout", ScopeBinding(blocked=True))
assert not agent.exists("settings.timeout")
agent.bind("settings.timeout", None)
assert agent.get("settings.timeout") == 30
assert agent.get("settings.mode") == "fast"
root.dispose()
```

Unlisted fields inherit only from the chosen parent, not from the sources of
imported Identities. Importing a field does not implicitly import a provider's
other fields, Scope ancestry, or lifetime. To block all fallback for a target,
use `ScopeBinding(blocked=True)`; to write directly to shared storage, put its
Identity first or pass it alone.

Payload cleanup does not reset binding configuration. A retained Scope keeps
its ordered route and barriers; expired values are never restored. An explicit
binding retains the data slots it can reach until its Scope has no viewers.
This does not extend registrations or external resource lifetimes: their exact
disposers still remove them. Withdrawing the final declaration clears that field's bindings.
These are visibility rules, not a security boundary.

For reloadable plugins, own declarations, registrations, contributions, and
cleanup through a plugin Context. Disposal does not undo arbitrary writes to
shared assign-mode values, object mutations, or file/network effects. Reusing
an Identity shares any still-owned data; using a fresh first Identity isolates
new writes. Resource ownership must cover every consumer.

## Reversible local bindings

Declare a field with `mode="register"` to use `register()`. It installs a value only when the first Identity has no value; imported and parent values do not prevent registration. The calling Context owns the installation and removes it during disposal; the returned idempotent disposer can remove it early:

```python
agent = Context()
request_declaration = {"request": {"abort": leaf(mode="register")}}
remove_declaration = agent.declare(request_declaration)
remove = agent.register("request.abort", abort_controller)
try:
    run_request()
finally:
    remove()
    remove_declaration()
    agent.dispose()
```

An inherited value can be shadowed by a registration in a child Scope. Contexts sharing the same local identity cannot register competing values: remove the existing registration before installing another. `set()` and `delete()` reject `register` fields, including fields with no local value. Container deletion rejects the entire operation if any descendant uses `register` mode. `assign` fields reject `register()` instead. These modes govern the binding, not the mutability of the stored object.

Until a scoped registration is withdrawn, its writing Scope must keep the same first Identity. This applies to every Context sharing that Scope and store, including `fork(bindings=...)`. Unbinding or moving the first Identity into a fallback position raises `ContextPathError`. The writer may change fallback Identities and `blocked`. A different Scope sharing the Identity can still unbind or switch to another Identity.

Context checks the whole batch once before applying any bindings. Store mutations are not reentrant. While a mutation is in progress, iterators and finalizers must not modify the same store, even through a different Context. Slyme does not check for this.

Registration cleanup targets the original leaf, Identity and token, not the current declaration at that path. Withdrawing the last declaration clears the leaf's storage even if someone still holds a disposer. For scoped fields, releasing the last Scope that retains an Identity also clears its data.

## Registered capabilities {#capabilities}

Functions, Nodes and service objects can be stored in register-mode fields. Retrieve them through an explicit path and call them with their ordinary arguments. Lookup follows the accessing Context's Scope; values retain their identity and are not automatically bound or executed. A sequential child Context can own both the declarations and registrations, withdrawing values before declarations when disposed.

```python
from collections.abc import Callable

from slyme.context import Context, leaf

root = Context()
owner = root.fork()
owner.declare({"services": {"greet": leaf(mode="register")}})
greet = "services.greet"
owner.register(greet, lambda name: f"Hello, {name}")
child = root.derive()
callback: Callable[[str], str] = child.get(greet)
assert callback("Slyme") == "Hello, Slyme"
owner.dispose()
root.dispose()
```

Use ordinary functions for local operations and Nodes when parameter binding, Auto or higher-order composition is needed. To call a registered Node, retrieve it with `task = child.get(task_path)`, then call `task(child, **overrides)`. Context fields are accessed through `get()`; they do not become object attributes.

## Effects and disposal

`Context.state` and `Lifecycle.state` are read-only strings: `active`, `dispose_pending` (waiting for cleanup after an ancestor begins disposal), `disposing`, or `disposed`. Reading state never starts cleanup and remains available after disposal.

`ctx.effect(setup)` owns one setup and its cleanup. A synchronous setup runs immediately and returns an early disposer. If setup returns an awaitable, `effect()` returns an awaitable resolving to that disposer; use `await await_result(ctx.effect(setup))` when either form is possible. Async setup is owned before it starts: owner disposal waits for it and then runs its cleanup, even if its caller never awaited registration. Await setup before using the resource it acquires. Setup remains responsible for undoing partial acquisition if it raises before returning cleanup.

Each asynchronous call returns a single-use coroutine. Repeated calls to `ctx.dispose()` or an early disposer wait for the same underlying operation without repeating cleanup. To await one returned coroutine multiple times, explicitly share it with a Task or `SharedAwaitable`; setup registration follows the same single-use rule.

A parent strongly owns its child Contexts. Each Context calls directly owned disposers in reverse registration order. With `dispose_mode="sequential"`, it waits for each before calling the next; `"batch"` calls all before joining their asynchronous results. Construction, `fork()`, and `derive()` default independently to sequential mode. Nested groups and shared waits are described in [Lifecycle](./lifecycle.md#cleanup-groups). `dispose()` runs synchronous cleanup immediately and returns `None` when complete, or an awaitable for the unfinished asynchronous cleanup. Use `await await_result(ctx.dispose())` for either case, importing `await_result` from `slyme.execution`. An async continuation is not scheduled until awaited; merely discarding it leaves disposal unfinished. Once scheduled, its task survives waiter cancellation. Early effect disposers follow the same completion protocol. Cleanup continues after failure, then raises an exception group containing only failures in reverse registration order, regardless of completion order; repeated calls share the completion and reproduce its terminal failure without repeating cleanup. A disposed Context rejects further data and lifecycle operations.

Before running any cleanup, `dispose()` synchronously forbids mutations throughout its owned Context subtree, including new effects and child Contexts. Mutation checks inspect only the receiving Context's state, independent of lifetime depth. Each Context remains readable until its own release. A child awaiting its turn may still be disposed early; cleanup already in progress keeps its shared completion. Contexts outside the ownership subtree remain mutable even when they share or inherit its Scopes. This does not cancel running Node tasks or freeze the objects stored in Context values.

Setup and cleanup must not reenter disposal of themselves, their owning Context, or an ancestor, or wait for disposal that includes themselves. These calls are unsupported; Lifecycle does not detect such reentry or wait cycles. Signal an external coordinator to dispose instead. An independent task may dispose the owner while setup or cleanup is pending: disposal waits for that operation, which must not wait back on disposal. During disposal, pending setup can finish acquisition and return cleanup, but cannot make new Context mutations or registrations.

Disposing a Context removes it from the viewer sets for its Scope and every ancestor; it does not detach or destroy `ctx.scope`. A value installed by `set()` remains stored while another active Context in the same application root can view its Context-binding identity. A value installed by `register()` is additionally removed when its owning Context or exact disposer runs. Compose entries likewise remain until their exact disposers run. Data visibility never guarantees that an external resource inside a value is still open: its effect owner may have already closed it. Align resource ownership with every Context that may use it, and dispose child Contexts deterministically rather than relying on garbage collection.

Scoped entries track the observed Scopes for each identity and remove its values when the last viewer leaves, without scanning unrelated Scope bindings. Reusing a retained Scope, directly or as an ancestor, restores its viewer registration and preserves its original identity binding; values already cleared are not restored.

Each store keeps a weak-key usage record per Scope containing its Context viewers and a set of bound paths. Only writes and bindings to scoped leaves add paths. Unbinding a path removes it from the set. Container deletion validates all descendant modes before visiting each selected leaf once, independently of the viewer index. Deleting a value preserves its index entry, identity ownership, and isolation barrier. The last viewer's release removes identity ownership but retains the Scope's binding history. Withdrawing the last declaration clears the bindings and removes the path from active Scope indexes.

Reusing a released Scope, including as an ancestor, looks up only its recorded paths to restore surviving identity ownership, without scanning the store or enumerating weak keys. A Scope drops stale paths at this point, including paths withdrawn while it was idle. Redeclaring the same path creates a different entry and does not inherit an old binding. Cleared values are never restored. Data bindings have no cleanup order guarantee; dependencies requiring ordered cleanup belong in effects.

Scope viewers and binding identities store their owners directly in sets. Context disposal removes its viewer registrations and releases each unobserved Scope in the bindings; the final bound Scope's release removes the identity and its data. These internal registrations do not allocate per-member disposal callbacks. Cleanup continues across bindings and Scopes after a failure, and Context disposal reproduces its terminal failure on subsequent calls. If Scope release also fails, its exception propagates with the earlier cleanup failure as its `__context__`.

## Compose

`Compose[P, Q, R]` is a structural protocol, not a constructor. Its two methods
are `register(*args, **kwargs)` (signature `P`, returning a disposer) and
`resolve(*args, **kwargs)` (signature `Q`, returning `R`). Choose a concrete
implementation based on who should see a contribution:

- `ScopedCompose` stores one layer per active Identity. Its `factory(init)` takes
  a `ScopedLayerInit` with the writable `identity`. Pass the writing Scope
  first: `tools.register(scope, "read")`. The layer receives a unique
  `ScopedRegistration` retaining the original `scope` and `binding`.
- `SharedCompose` calls `factory(init)` with a `ComposeLayerInit` that has
  no Identity. All callers share one layer.
  Use `tools.register("read")`. Its token is a `ComposeRegistration` with
  no Scope or binding. The read-only `tools.layer` is `None` while empty.

`ScopedLayerInit` extends `ComposeLayerInit`. A factory accepting the base type
works with both implementations. A factory requiring `init.identity` works only
with `ScopedCompose`.

A layer implements just `register(registration, /, *args, **kwargs)`, returning
a synchronous disposer for that exact contribution. The `ComposeLayer` protocol
does not require inheritance. A layer accepting the base token works with both
implementations; one requiring `ScopedRegistration` works only with
`ScopedCompose`. The layer defines the remaining business arguments, indexes
and ordering. Capture fixed dependencies in the factory and check cross-layer
constraints in an outer operation.

```python
from slyme.context import ComposeLayerInit, Context, ScopedCompose, SharedCompose, leaf


class ValueLayer(dict):
    def register(self, registration, /, value):
        self[registration] = value

        def dispose():
            del self[registration]

        return dispose


def make_layer(init: ComposeLayerInit) -> ValueLayer:
    return ValueLayer()


def collect(compose, scope, *, local=False):
    layers = compose.layers(scope, local=local)
    return tuple(value for layer in layers for value in layer.values())


root = Context()
root.declare({"tools": leaf(mode="register")})
tools = ScopedCompose(factory=make_layer, query=collect)
root.register("tools", tools)
root.effect(lambda: tools.register(root.scope, "read"))

agent = root.derive()
remove_agent = agent.effect(
    lambda: agent.get("tools").register(agent.scope, value="shell")
)
assert tools.resolve(agent.scope) == ("shell", "read")
assert tools.resolve(agent.scope, local=True) == ("shell",)
assert len(tools) == 2
assert tools.resolve(root.scope) == ("read",)


def collect_shared(compose):
    layer = compose.layer
    return () if layer is None else tuple(layer.values())


shared = SharedCompose(factory=make_layer, query=collect_shared)
remove = shared.register("log")
assert shared.resolve() == ("log",)
remove()
assert shared.resolve() == ()

remove_agent()
agent.dispose()
root.dispose()
```

Both constructors require `factory` and `query`.
`compose.resolve(*args, **kwargs)` calls `query(compose, *args, **kwargs)`
without reserving any keywords. In the example, `collect` accepts a Scope
and `local`, while `collect_shared` needs no extra arguments. To run a different
query, call it directly as `other_query(compose, ...)`.

For a `ScopedCompose`, choose how to read the layers:

- `identities(scope)` follows the lookup route, including empty Identities.
  It expands each binding before its parent and yields each Identity once,
  respecting both Identity and binding barriers. `local=True` selects only
  the current Scope's first Identity.
- `layer(identity)` looks up a layer directly, returning `None` if absent.
- `layers(scope)` returns a lazy, single-pass iterator over existing layers
  in route order. Call it again for another pass. Without a Scope, `identities()`
  and `layers()` list all active layer keys and layers respectively.
  `local=True` requires a Scope. None of these reads creates a binding or layer.

Do not structurally mutate a Compose during query iteration. Snapshot selected handlers before invoking them. Snapshots retain objects but do not extend their external resources' lifetimes. Inspect application data through the layer's own interface; Compose does not reconstruct original values from an aggregate-only layer.

Each successful registration retains its unique token until exact disposal. `ScopedCompose` also retains the originating Scope. Compose returns a `once()` wrapper that removes its registration record, detaches the layer if this was its final registration, then invokes the layer disposer. The layer disposer needs no separate `once()` wrapper. Layer cleanup depends on live registrations, not its size, computed result, or truthiness; `len(compose)` counts registrations. A rejected registration must leave layer data unchanged. Register through Compose, not directly on layers returned by queries. Layer registration and disposal must not explicitly reenter their Compose's mutations. Arbitrary layer changes are not transactionally rolled back. Cleanup failures propagate and are replayed by repeated disposer calls without retrying.

On a `ScopedCompose`, `compose.bind(scope, binding)` replaces a local binding without creating a Context. Pass `None` to remove it. Existing registrations remain at their original Identity until their own disposers run.

`ctx.effect(lambda: ctx.get(path).register(target_scope, value))` looks up the `ScopedCompose` using `ctx.scope`, selects the registration layer explicitly, and owns withdrawal even if target_scope is unrelated. The disposer retains its original Compose target if the Context leaf is replaced. Direct compose.register leaves ownership to its caller. A child Context can register a different Compose at the same Context path to obtain an independent collection.

## Structured operations and projections

Context operates on paths and values; Tree projection belongs to Tree utilities
and Nodes. For a list of fields, use `[ctx.get(field) for field in fields]`.
For an arbitrary structure, map reads with the current data Tree rules:

```python
from slyme.context import Context, leaf
from slyme.tree import map as tree_map

ctx = Context()
ctx.declare({"user": {"name": leaf(), "age": leaf()}})
ctx.set("user.name", "Ada")
ctx.set("user.age", 36)
rules = ctx.get("$.tree.data.rules").resolve(ctx.scope)
values = tree_map(ctx.get, {"name": "user.name", "age": "user.age"}, rules=rules)
```

For local-only reads, map `lambda field: ctx.get(field, local=True)` instead.
Pure reads preserve values, including awaitables. `eval_tree` requires a registered evaluator for every leaf. It reads string paths, awaits results and can execute Nodes, so it is not a substitute for pure reads.
Use `.to(...)` for Node result projection, or traverse the Tree and call
`ctx.set(path, value)` for each explicit assignment. Context no longer exposes `extract` or `update_tree`.

`ContextView` provides only `get/exists/keys/to_dict/flatten` for reading and inspecting a subtree. It keeps a Context and a path prefix, forwards reads, and does not own data, Scope, or lifecycle operations. Its read-only `context` and `path` properties expose the owning Context and absolute path (an empty string for the root), including after disposal; they do not make disposed data readable. Views do not require Tree configuration.

`Context.flatten(path=None, *, local=False)` accepts a container path as a string; omitting it selects the root. ContextView delegates its `flatten()` call to this method with its prefix. Both return absolute string paths without copying leaf values.

For every declared container, `exists()` is true and `get()` returns a live view. Neither `default` nor `local` affects this lookup. A view does not remember the lookup's `local` flag: each read selects its own visibility. `keys()` and `to_dict()` preserve empty containers; `flatten()` includes only visible leaves.

```python
ctx = Context()
ctx.declare({"group": {"empty": {}, "value": leaf()}})
ctx.set("group.value", 1)
child = ctx.derive()
view = child.get("group", local=True)
assert child.exists("group.empty", local=True)
assert view.get("value") == 1
assert view.keys(local=True) == ("empty",)
assert view.to_dict(local=True) == {"empty": {}}
assert view.flatten(local=True) == {}
ctx.dispose()
```

`to_dict()` projects visible Context leaves into nested ordinary dictionaries for display or serialization. Across different stores, this projection cannot distinguish a mapping-valued leaf from equivalent nested Context paths. `flatten()` instead returns the exact visible `dict[str, Any]` leaf mapping:

```python
leaf_declaration = {"settings": leaf()}
tree_declaration = {"settings": {"theme": leaf()}}
mapping_leaf = Context()
mapping_leaf.declare(leaf_declaration)
mapping_leaf.set("settings", {"theme": "dark"})
nested_path = Context()
nested_path.declare(tree_declaration)
nested_path.set("settings.theme", "dark")

assert mapping_leaf.get("settings") == nested_path.to_dict("settings")
assert mapping_leaf.flatten() == {
    **mapping_leaf.get("$").flatten(),
    "settings": {"theme": "dark"},
}
assert nested_path.get("settings").flatten() == {"settings.theme": "dark"}
```

Both methods resolve the bound Scope's effective Identity and parent view by default and accept `local=True`. A `ContextView` accepts only relative string paths for subtree access; the empty string addresses the view itself and is the default for `keys()` and `to_dict()`. Use Context directly for absolute path lookups. The view’s `flatten()` result still contains absolute store paths. Neither method copies leaf values. To materialize values into a new root, create it, declare all copied paths, then call `snapshot.set(path, value)` for each pair in `ctx.flatten("app").items()`. Select an application subtree such as `app`; all copied fields must use `assign` mode. Root flattening also includes the register-mode framework configuration. `register` fields require explicit `register()` calls on the new owner; a snapshot does not transfer ownership.

Copying a Compose value shares the instance, not ownership of its registrations.
A new root's fresh Scope cannot see contributions registered on the source Scope
in a `ScopedCompose`. Reusing the source Scope restores that visibility without
sharing the two roots' Context stores. A `SharedCompose` exposes the same layer
regardless of Scope.

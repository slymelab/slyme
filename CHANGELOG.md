# Changelog

All notable changes to Slyme will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Slyme is currently in the 0.x development stage, so minor releases may include
breaking changes when they are documented here.

## [Unreleased]

### Scoped and shared composition (breaking)

- `Compose` is now a protocol with independent registration and query signatures.
  Replace `Compose(...)` with `ScopedCompose(...)` for Scope-based lookup.
  Use `SharedCompose(factory=..., query=...)` for one layer, registration
  without a Scope, and a read-only `layer` property.
- Both implementations call `factory(init)`. Use `ComposeLayerInit` for a factory
  that works with either. The writable `identity` now belongs to its subclass
  `ScopedLayerInit`, supplied by `ScopedCompose`. For a no-argument layer
  constructor, pass `factory=lambda _: Layer()`.
- Queries receive the Compose itself, not a `ComposeView`. Move selection into
  the query with `compose.layers(scope)`. This returns a single-pass iterator.
  Use `compose.identities(scope)` for the full route and `compose.layer(identity)`
  for a direct lookup. `ctx.identities(path, scope=None, *, local=False)`
  exposes the equivalent route for a declared leaf.
- Pass `factory` and `query` at construction. `compose.resolve(*args, **kwargs)`
  calls `query(compose, *args, **kwargs)`. It no longer selects a query or
  reserves any keyword arguments. Call another query directly if needed.
- `ComposeRegistration` is a unique token. Layers requiring the original
  Scope and binding must accept `ScopedRegistration`. Static inspection
  distinguishes `slyme.scoped_compose` from `slyme.shared_compose` without
  querying either.

### Declarations and string paths (breaking)

- Replace `Schema` and `ContextStore` with one internal store per root.
  Import `leaf` and `container` directly from `slyme.context` instead of
  calling `Store.leaf()` and `Store.container()`. `Store` is no longer exported.
  Reuse declaration dicts across roots, not runtime storage. First declaration
  creates the entry; final withdrawal also clears saved bindings for inactive
  Scopes.
- Remove `Ref`, `ref()` and `ContextKey`. Pass string paths directly; `get()`
  returns `Any`. `keys()` lists direct child keys. `flatten()` returns absolute
  string paths. Use `"$.tree.data.rules"`, `"$.eval.handlers"` and
  `"$.inspection.tree_rules"` directly instead of importing path constants.
- Annotate reusable declaration dicts with `DeclarationTree` from
  `slyme.context`. Both `leaf()` and `container()` return a `Declaration`.
- Check path and declaration argument types statically. Passing the wrong
  Python type no longer guarantees a `TypeError`. The store still checks
  path syntax, leaf and container placement, and declaration conflicts.
- Rename `Context.resolve()` to `Context.entry_def()`. Use
  `ctx.entry_def(path)` for one live, read-only `EntryDef`. Iterate
  `for path, entry in ctx.entry_defs.items()` for a read-only snapshot of all
  declarations.
  Definitions do not retain paths or stored values. They remain readable until
  final withdrawal or root disposal and never follow replacement definitions.
- All declared containers exist, even with no visible leaves. `get()` returns
  a live view without scanning descendants. `keys()` and `to_dict()` include
  empty containers; `flatten()` still lists only visible leaves. `local=True`
  filters leaf values, not container structure.
- Context manages Scope acquisition and release. Dispose the root Context
  to release its store.
- Auto and `eval_tree` read strings as paths. Plain bindings remain literal.
  Every leaf requires an exact-type evaluator before any batch runs. Results
  are not evaluated again.

### Static inspection (breaking)

- `inspect(value, rules=...)` expands Tree structure only. Remove environment
  and interpreter dispatch and the separate type and raw-value registries.
  `$.inspection.tree_rules` is the only inspection configuration. Pass the
  resolved rules directly; Node execution and Auto evaluation are unchanged.
- The graph uses integer indices for the root, child keys and child values.
  Shared objects and cycles reuse records. Each handler supplies an optional
  stable `type_name` and `include_value` flag through `TreeAux.metadata`.
  Only the default scalar handlers retain values. Unhandled objects no longer
  disclose their Python class name or value.
- Context declarations and their configuration types live in
  `slyme.context.store` and are re-exported by `slyme.context`.

### Store-wide leaves

- `leaf(scoped=False)` shares a single slot across all Scopes in a Context
  tree. All Scopes see the same fixed `binding()` from declaration onward,
  even before the first write. Shared fields participate in local reads and
  cannot be rebound.
  Assignments persist across writer disposal; registrations retain their owner.
- **Breaking:** the three built-in Tree, evaluation and inspection Compose fields
  now use shared registration. Bind the Compose object, not its path, to isolate
  contributions. Child `local=True` projections now include those fields.
- Container deletion validates all selected leaves before deleting assignments,
  including shared ones. Large sparsely written subtrees may take longer to delete.

### Scope boundaries

- **Breaking:** child Scopes must be the root Context's Scope or descendants.
  Use `app.fork(scope=app.root.scope.fork())` for a sibling visibility branch,
  or create a separate root for an independent environment.

### Scope bindings (breaking)

- `ctx.derive()` is shorthand for `ctx.fork(scope=ctx.scope.fork())`. For a
  different visibility parent or label, pass an explicit Scope to `fork()`.
  Construction, `fork()` and `derive()` accept a `bindings` mapping keyed only
  by scoped leaf paths. Paths and bindings are checked once before any are
  applied. Iterators and finalizers must not reenter mutations of the same store.
- Use `ctx.bind(path, binding)` to change one field on the current Scope.
  Configure Compose layers directly with `compose.bind(scope, binding)`.
  Pass `None` to remove a local binding. Create Scopes with `scope.fork()`.
  Binding is assignment, not a reversible registration.
- Until a scoped registration is withdrawn, its writing Scope cannot unbind
  the field or change its first Identity, including through `fork(bindings=...)`.
  It may change fallback Identities and `blocked`. Other Scopes sharing the
  Identity can still rebind. Compose bindings are unchanged.
- Add `ctx.binding(path, scope=None)` and `compose.binding(scope)` to inspect
  a local `ScopeBinding` without inheriting or creating one.

- Exclude local documentation dependencies from source distributions.

- Remove `slyme.node.exception`; Node calls now propagate original exceptions
  and exception groups unchanged instead of wrapping them in exception records.

- Context uses explicit `dispose()` rather than the context-manager protocol;
  release it in `finally` and await asynchronous cleanup with `await_result`.

### Single-path Context operations (breaking)

- Remove the `*_many` methods on Context. Use `entry_def`, `set`,
  `delete` and `register` for individual targets. Separate calls are not a
  transaction. Deleting a container still validates every descendant's mode
  before removing any values.
- Remove `Context.extract/update_tree`. Use ordinary reads or Tree mapping with
  `ctx.get` for extraction, and Node result projection or Tree traversal with
  `ctx.set` for writes. `eval_tree` is not a pure-read replacement: it evaluates
  string paths and Nodes and awaits their values.
- Node validates result destinations before writing, calls `ctx.register` for
  each registration, then `ctx.set` for each assignment. Duplicate registration
  targets fail before writing; duplicate assignment targets keep the last value.
  Registration failure withdraws this result's installations in reverse order
  and prevents assignments. Assignment failure does not undo registrations
  or earlier assignments.

### Node API (breaking)

- `node` and `Node` default to `inject_ctx=False`, adapting native functions. Use
  `inject_ctx=True` to pass execution Context into the function. Node calls still require
  `task(ctx, **kwargs)` in both modes; no signature reflection is performed.
- Add optional `result_to` and `.to(result_to)`: publish the successful result, or a
  selected result tree, using each destination's declared assign/register mode,
  then return the original object. Registrations belong to the execution Context;
  they do not dispose the returned object. None disables result binding. Projection is
  prevalidated; application follows Context's non-transactional write semantics.
- Add `auto_partial(**params)`, equivalent to partial with each supplied value
  wrapped in auto. Binding remains lazy and later overrides win before evaluation.
- Replace Wrapper, AnyWrapper, wrapper, WrapperExceptionRecord, NodeElement and
  the Node.wrappers field with ordinary higher-order Nodes. `wrap(outer,
  inner, task)` binds `wrapped` outermost first, with the target last. One Node
  returns unchanged; at least one is required. Bind business arguments before wrapping;
  there is no implicit forwarding. Original exceptions propagate unchanged.
- `Node[P, R]` now retains the full original callable signature, including Context
  in P for inject_ctx=True. `.func`, partial, replace and to preserve that signature;
  async constructors infer completed results. `AnyNode[R]` erases parameters only.
  Keyword bindings remain dynamic; inject_ctx/signature consistency is explicit config.
- Configuration properties are read-only. Partial merges business bindings;
  replace replaces params/result_to/metadata. Function and Context mode stay fixed.
  Inspection follows nested Node bindings and exposes Context mode and result destinations.
- Node construction is the single snapshot boundary for params and metadata.
  Configured decorators retain references until applied, avoiding a redundant
  copy. Changes before application affect the new Node; later changes do not.
  Result destination trees and nested payloads retain their original references.

### Import paths

- `slyme.tree` and `slyme.execution` are now the canonical public modules.
  `slyme.utils.tree` (including `core` and `common`) and
  `slyme.utils.execution` re-export the same objects for compatibility.
  Importing either legacy module emits a `DeprecationWarning`.
  `slyme.utils.exception` and `slyme.utils.warning` remain unchanged.
  These compatibility modules will be completely removed in **0.3.0**;
  update imports to the canonical paths before upgrading.

### Added

- `slyme.tree.flatten_one()` exposes the shared one-level traversal operation,
  returning the selected handler, children, and TreeAux. Resolvers with
  `takes_aux=True` require an explicit `traverse_aux`.

- Node decorators and constructors accept auxiliary metadata.
- Read-only `Context.state`, `Lifecycle.state`, and `ContextView.context` / `path`.

- Generic `Context[A]` facets, created by an optional synchronous `facet_factory`
  on Context construction, `fork()`, or `derive()`. Facets are per-Context,
  remain available after disposal, and are not inherited or automatically
  disposed. Factory return types determine facet types; bare Context defaults
  to Any. Derive bindings are installed before the factory runs.
- Immutable `Context.dispose_mode` selects sequential LIFO or batch cleanup.
  Context construction, `fork()`, and `derive()` default independently to
  `"sequential"`; batch groups join all cleanup and report failures in reverse
  registration order. Nested Contexts and shared early disposers compose cleanup
  dependencies without an additional Effect grouping API.
- Context-owned Tree rules and Auto evaluators, installed by `context/default.py`
  in independent Composes at `$.tree.data.rules` and `$.eval.handlers`.
  Defaults follow normal Scope visibility with no root fallback and are released
  with their root Context.
- Stateless module functions in `slyme.utils.tree`, including `flatten`, with
  explicit immutable `TreeRules` and public `TreeHandler`. Reconstruction uses
  `TreeDef.unflatten()` directly.
  Each Context operation captures effective rules once; the store normalizes
  declarations independently of runtime Tree rules.
- Per-call `TreeResolver(func, takes_aux=False)` replaces `is_leaf` and the
  pre/post resolver lists. It can force a leaf, select a handler, or defer to
  exact-type lookup. Traversal constructs paths only for path output or a
  resolver requiring `TraverseAux`; Context does not install resolver fields.

- Exposed `EntryDef`, `Declaration`, `Config`, `LeafConfig`, and `ContainerConfig`,
  plus `ctx.entry_def(path)` and the `ctx.entry_defs` mapping property for
  metadata introspection. Withdrawn entries reject config and metadata reads with `LookupError`.
- Added `slyme.utils.exception.exception_group(message, excs)` with native groups
  on Python 3.11+ and a simple Python 3.10 fallback preserving catch semantics.
- Added `slyme.utils.execution.once()` to share a callback's first result or
  failure, and `SharedAwaitable` for lazy, cancellation-isolated shared waits.
- Added explicit `Auto(tree)` parameter bindings and per-call keyword overrides
  for Node and Wrapper. `delete(name)` removes a saved binding.
- Added `Wrapper.compose()` to assemble outermost-first callable chains without
  execution, preserving live wrapper parameters and caller-controlled Contexts.
- Added `slyme.utils.execution.run(generator)` to drive ordinary generator
  control flow, returning synchronously until a yielded awaitable requires an
  asynchronous remainder. Awaited errors are thrown at the suspended yield.
- Added `slyme.utils.execution.await_result()` to await an immediate or asynchronous
  result without starting a loop or offloading synchronous work.
- Unified Node, Auto, and Wrapper execution around actual returned values;
  async dependencies and child cleanup can promote a synchronous parent call.
- Unified Context setup and cleanup through `effect()` and `dispose()`, including
  owned asynchronous setup and cancellation-safe repeatable cleanup completion.

- Added a pytest-based unit and integration suite with asynchronous tests,
  property-based checks, branch coverage enforcement, and Python 3.10–3.14 CI.
- Added locked development dependency groups, Ruff and mypy quality gates,
  pre-commit/pre-push hooks, CodeQL, dependency review, and Dependabot updates.
- Added verified package builds, trusted PyPI publishing with provenance
  attestations, contribution guidance, issue templates, and a security policy.
- Added nested declaration dicts with explicit `entry_def(path)` lookup,
  leaf/container-aware recursive merging, independent declaration ownership,
  and exact reversible teardown.
- Added immutable `Scope` identities with names, C3 multiple inheritance across
  otherwise unrelated visibility roots, and unique visible-name lookup.
- Added single-parent Context lifetime trees with synchronous and asynchronous
  effects, recursive owner-local LIFO disposal, and explicit Scope binding.
- Added lifecycle-owned `Context.register()` and `declare()`
  operations, each with an exact disposer for optional early cleanup.
- Added `Context.flatten(path=None, *, local=False)` for exact visible path-to-value
  leaf mappings of the root or a selected container.
- Added `ScopedCompose` and `SharedCompose` for reversible registrations in
  application-defined layers, resolved through caller-supplied queries.
- Added per-target identity bindings for sharing Context and Compose storage.
- Added store-owned write modes and immutable `Identity` objects with optional
  identity-level barriers. `ScopeBinding` specifies identity and Scope-local
  barriers independently of payload lifetime. Both default to unblocked.

### Fixed

- Lifecycle diagnostic tests wait for asyncio's exception handler without
  depending on version-specific shield reporting timing or message text.
- The built-wheel CI smoke test uses current Context initialization and
  Compose layer registration APIs.
- Context construction owns children before Scope restoration and uses disposal
  for restoration or default-installation failures. Internal finalization shares
  its first result or failure through per-instance `once` wrappers.
- Lifecycle disposal follows Python's `finally` semantics: a finalization failure
  propagates with any cleanup failure retained as its implicit exception context,
  without rewriting exception causes.
- Lifecycle and effect disposal share execution through `once` and
  `SharedAwaitable`. Each effect waits for its own setup before cleanup;
  independent tasks can dispose an owner while setup or cleanup is pending.
  Setup and cleanup must not reenter or await disposal containing themselves;
  Lifecycle does not detect these unsupported calls or wait cycles.
  Background failures are not retrieved just to suppress asyncio's
  unobserved-exception diagnostics.
- Aligned Node and Wrapper deletion documentation and tests with idempotent
  removal of absent bindings. Context regression tests cover explicit Scope
  reuse after disposal, field withdrawal, and collection of detached values.
- Retained sparse binding history in weak-key Scope usage records. The final
  viewer releases identity data without discarding the index; reusing a Scope
  restores only its indexed bindings without scanning the store. Withdrawal
  clears bindings immediately. Idle Scopes drop stale paths on reuse.
  Root Context disposal invalidates remaining entries.
- Reused a single parent Scope's C3 order directly when constructing a child,
  making single-parent construction linear in the ancestor count.
- Replaced exception-driven missing-identity scans with direct lookups. Context
  lookup stops at the first value or inheritance barrier; Compose traversal
  deduplicates shared identities.
- Made Context mutation checks constant-time by closing the ownership subtree
  before cleanup, preserving readable cleanup and recursive LIFO disposal.
- Separated Context binding storage from Compose: each identity has one record
  for its value, barrier, registration token, and observed Scopes. Scope usage
  records combine viewer ownership and a sparse store-entry index.
- Indexed Context bindings by Scope so viewer registration and release visit
  only related leaves, preserving Scope reuse without retaining removed values.
- Auto reads string path batches directly through `Context.get()`.
- Moved exception context enrichment into failure handlers so successful Node
  and Wrapper calls do not allocate exception context managers or messages.
- Indexed store entries by complete path for direct Context lookups while
  preserving tree-based traversal and exact declaration teardown.
- Made ownership removal constant-time on average and synchronous ownership
  traversal linear-time, preserving recursive LIFO cleanup.
- Preserved Context disposal failures after a cancelled waiter so every later
  disposal call observes the same terminal result without repeating cleanup.
- Released Context-owned `register()` values when their final declaration is
  removed, without weakening public Compose ownership.
- Auto evaluates all sibling Nodes before reporting errors, without cancelling
  siblings on failure. Successful children dispose immediately; failure cleanup
  completes before reporting child and cleanup errors together.
- Prevented Context updates from changing store-owned leaf/container roles.

### Removed

- Removed runtime Schema `value_type` declarations and config generics; value
  typing belongs to the caller.
- Replaced custom Metadata/config merging with `Metadata.equals(other)` and
  fixed role/write-mode compatibility. Metadata uses identity shortcuts and
  per-key declaration ownership; representatives are the earliest active
  originals. Withdrawal and reads require no user comparisons.
- Separated `EntryDef.config` from its cached read-only `metadata` snapshots.
  Configs implement fixed `equals` methods; `Config` is a union alias.
  `leaf()` and `container()` return `Declaration`.
  Metadata snapshots are rebuilt lazily only after visible representative changes.

- `Context.install()` and dynamic method lookup through `$.methods`. Register
  functions or Nodes in declared fields, retrieve them with `get()`, and pass
  arguments explicitly. Context attribute access no longer consults scoped data.

- Removed `Compose.one()`, `collect()`, `merge()`, and generic entry snapshots.
  Define layer storage and queries explicitly; inspect live layers with `layers()`.
- Mutable global Tree/evaluator registries and `utils.registry`; scoped Compose
  contributions replace registration APIs. Root views include `$`, so bulk
  assignment snapshots must select assign-mode business fields explicitly.

- Removed `NodeTerminate` and its automatic source-node annotation.
- Removed the `Continuation` class and its chain, batch, and sequential APIs.
  Use `run(generator)` with native loops and exception handling; consumers own
  scheduling, result collection, and error aggregation.
- Removed `slyme.utils.awaitable`; import `await_result` from `slyme.utils.execution`.
- Removed `TypeRegistry` and `TreeEngine.allow_inheritance`. Tree handlers and
  Auto evaluators use exact type keys; subclasses
  require explicit registration. Explicit Tree resolvers remain supported.
- Removed `Context.mutate()`. Use separate `drop()` and `update()` calls for
  deletion followed by assignment; the two calls are not one transaction.
- Removed `contains_eval_type()`, `EvaluationPlan`, `prepare_eval_plan()`, and
  `execute_eval_plan()`. `eval_tree()` handles traversal, batched evaluation,
  and reconstruction directly without an intermediate evaluation plan.
- Removed execution-mode decorators and separate async Node, Wrapper, evaluator,
  sequence, and Context lifecycle APIs. Use the unified APIs and `await_result()`
  when immediate and awaitable results are both possible.
- Removed `Context.isolate()`.
- Removed the `ContextElement` base class; Context and ContextView retain their
  data access methods without a shared abstract base.
- Removed `ContextView.extract()`. Views provide only `get/exists/keys/to_dict/flatten`;
  use Tree mapping for tree-shaped extraction.
- ContextView accepts only relative string paths; use Context directly for absolute
  lookups. Its `flatten()` output remains keyed by absolute paths.
- Removed `Context.contribute()`. Use
  `ctx.effect(lambda: compose.register(scope, value))` for owned contributions.

- Removed `slyme.builder`; use ordinary Python functions to assemble Node graphs.
- Removed `slyme.cli`, its argparse helpers, Context argument metadata, and
  general-purpose Ref metadata so the core model no longer embeds input-adapter
  configuration.
- Removed `Node.run()`, `AsyncNode.run()`, and their convenience runner module;
  applications now construct Context, handle external inputs and outputs, and
  invoke Nodes explicitly.
- Removed the experimental runner, command package, command-line entry point,
  and their runner-only output metadata.
- Removed the Def/Exec split and recursive `Node.prepare()` compilation model;
  Node and Wrapper objects are now directly callable.
- Removed the legacy asynchronous decorator aliases; use `@node` and
  `@wrapper`, which compose immediate and awaitable results.
- Removed positional Scope injection from Node factories.
- Removed Context hooks and the asynchronous mirrors of locally synchronous
  Context operations.
- Removed the public Context data-container type and Context Tree
  registration; runtime Context objects remain opaque Tree leaves.
- Removed `Context.clear()` and `collect_leaves()`; empty declared containers
  remain visible, and `flatten()` returns path-keyed leaf mappings.
- Removed `Context.diff()`, `ContextDiff`, and `DIFF_MISSING`.
- Removed whole-graph Node structure validation. Node and Wrapper parameters
  may contain arbitrary nested values.
- Removed `Ref.key_path` and its `CallKey`, `KeyPathExpr`, and `P` helpers.
- Removed the global open-path `R` and reference deletion; applications now
  declare Context paths through `Context.declare()`.
- Removed Schema attribute paths, `Schema.from_refs()`, `RefLike`, and the
  `...` declaration shorthand.

### Changed

- Tree flattening and leaf iteration use explicit stacks, preserving depth-first
  order and lazy child iteration without recursive traversal calls.
- Postpone annotations consistently across source and tests, avoiding repeated
  type-expression evaluation when creating `once` and execution callbacks.
  Raw runtime annotations are strings; the minimum Python version remains 3.10.
- Root Contexts require sequential disposal to keep framework defaults available
  throughout cleanup. Batch disposal remains available on child Contexts.
- `Context.fork()` and `Context.derive()` create base Context instances;
  `Scope.fork()` creates a base Scope, without propagating receiver subclasses.
- Tree traversal represents leaves with `None` internally, avoiding placeholder
  container data and redundant flatten flags in both traversal paths.
- Node and Wrapper execute directly in `__call__`, without separate `_call`
  methods or nested Wrapper continuations. Node Auto evaluation remains deferred
  to each `call_next` invocation, preserving short-circuiting and Context selection.
- Both Compose implementations require a layer factory and a query.
  `ComposeLayer` requires synchronous `register(token, /, *args, **kwargs)`
  returning a synchronous disposer, with no separate deletion method;
  `ScopedCompose.register(scope, /, *args, **kwargs)` forwards business arguments and
  returns an exact, single-execution disposer that also owns registration and
  empty-layer cleanup. `ScopedCompose.layers()` exposes live layers without reconstruction.
  Default Tree/Eval layers reject duplicate exact classes within one Identity;
  child layers can override ancestors. Their queries return snapshots.
- Lifecycle owns single execution and failure replay for declaration and
  registration cleanup. Leaves enforce write modes and use registration
  tokens to protect the writing Scope and withdraw only the original value.
- The store owns viewer and reverse indexes; private bindings own their identities
  and values. ContextView delegates data access through Context.
- Context coordinates a shared store and one owned Lifecycle. Normal access
  checks the calling Lifecycle; cleanup uses exact ownership records.
- Context owns the single parent/child tree and exposes a `children` snapshot.
  Lifecycle is bound to its Context, with no independent parent or finalizer;
  child disposal is an effect preserving registration-order LIFO cleanup.
- Exported the Context-owned `Lifecycle` type.
- The store retains active viewers until disposal and clears withdrawn fields.
- Context and effect disposal use generator control flow for immediate and
  asynchronous cleanup, preserving recursive LIFO order, continued cleanup
  after failure, repeatable results, and cancellation protection.
  Lifecycle owns the cleanup loop and groups failures in cleanup execution order.
- Auto calls all independent evaluator groups before scheduling asynchronous
  results, collecting path and Node failures
  into nested exception groups without cancelling siblings. Group messages list
  failed input indices; partial successful results are not exposed. Node and
  Wrapper records retain ordinary failures, including ordinary exception groups,
  through `__cause__` without a duplicate exception field.
  Caller cancellation follows asyncio propagation without aggregating partial
  batch results; Context-owned child cleanup may continue after evaluation exits.
- Renamed `slyme.utils.pytree` to `slyme.utils.tree`, `PyTree*` types to `Tree*`,
  and removed the process-global engine registry, including its namespace
  from `pytree_engine` to `tree_engine`. No compatibility aliases are provided.
- Scope viewers, Context-binding identities, and store declarations use direct
  ownership records managed by internal registration and cleanup methods. Compose
  keeps contributing Scopes by registration token and removes each layer after
  its last registration is withdrawn. Cleanup failures are replayed; cleared
  values do not return when an identity is reused.
- Raised the minimum supported Python version from 3.9 to 3.10, following the
  upstream CPython maintenance lifecycle, and adopted native 3.10 typing syntax.
- Node and Wrapper build parameters now use explicit `get()`, `set()`, and
  `reset()` methods. Parameter names may overlap framework API names without
  changing attribute behavior.
- Node and Wrapper factories construct the same graph element types for
  immediate and asynchronous functions without inspecting signatures.
- Node and Wrapper calls now pass their current static parameter containers
  directly to user functions instead of creating an implicit frozen snapshot.
- Auto reconstructs Tree containers and preserves evaluator result identities.
- Each root creates a store with independent framework defaults. Declare paths
  and assign values separately with `declare()` and `set()`.
  `root` is a fixed field rather than a property.
  Every Context data access rejects undeclared paths.
  The store is the only source of container structure; an application root stores
  flat entry-indexed bindings by Scope, uses `to_dict()` for a nested projection,
  and uses `flatten()` for the exact leaf mapping.
- Replaced `replaceable` with the leaf `mode`: `"assign"` (default)
  permits `set()`/`delete()`, while `"register"` permits `register()` and
  exact disposer-based removal. Replaced `Context.add()` with `register()`;
  assignments and registrations cannot overwrite or delete one another.
- `Context` now has one lifetime parent and one bound Scope. `fork()` creates an
  owned child and shares the Scope by default; a forked Scope provides an
  explicit local data layer. Context CRUD always uses the bound Scope.
- `Scope.fork()` now creates only a single-parent child; C3 multiple inheritance
  uses explicit `Scope(parents=(...))` construction. Context roots track the
  exact live Context viewers for every Scope instead of anonymous counts.
- Scope construction is keyword-only. Its `parents` input accepts a Scope or a
  tuple, while the stored `parents` attribute is always a tuple.
- `Context.root` owns the application store and lifetime subtree.
  Scope C3 order is independent of the Context
  lifetime tree and has no common-root restriction.
- Auto evaluation now gives every child Node an owned Context with a distinct
  child Scope inheriting the caller's Scope, and disposes it before parent
  execution continues. Asynchronous Auto evaluation awaits cleanup, including
  after cancellation.
- Context trees, mutable store declarations, and Compose values are now
  single-thread-owned. Asynchronous evaluation invokes synchronous child Nodes
  inline instead of moving live Context state into worker threads; applications
  explicitly offload ordinary value computation when needed.
- Removed `slyme.node.signature`, `Spec`, `spec()`, parameter sentinels, and
  `reset()`. Nodes store only explicit bindings; function defaults, variadic
  declarations, and argument validation follow Python's native call semantics.
  Framework call arguments are positional-only and do not reserve business keys.

## [0.1.1] - 2026-08-26

### Added

- Added the immutable `RefFactory` and global `R` shorthand for constructing
  references with attribute syntax.
- Added `Arg` metadata and the `slyme.cli` argparse integration for declaring,
  parsing, and validating external inputs.
- Added `Node.run()` as the high-level application boundary for preparing a
  Context, validating inputs, executing a Node, and extracting outputs.
- Added the `slyme-developer` Agent Skill with application-development guidance.
- Added an experimental runner, command package, and command-line entry point.

### Changed

- Unified synchronous and asynchronous function decoration under `@node`,
  `@expression`, and `@wrapper`.
- Added automatic `async def` detection and explicit `mode="sync"` /
  `mode="async"` overrides. Return annotations are not used for mode detection.
- Normalized `RefFactory` values transparently across Context, Node, and CLI
  APIs.
- Updated the documentation and examples to use `R`, `Arg`, and `Node.run()` as
  the recommended application-facing APIs.

### Fixed

- Fixed `RefFactory` normalization in `Context.extract()` and related Context
  operations.
- Fixed documentation examples and mobile code-block overflow.

[Unreleased]: https://github.com/slymelab/slyme/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/slymelab/slyme/compare/v0.1.0...v0.1.1

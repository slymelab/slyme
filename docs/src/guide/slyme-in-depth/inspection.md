# Inspection

`inspect(value, *, rules, resolver=None, budget=None, max_depth=None)` expands static structure using [Tree rules](./tree-in-slyme.md). It does not run Nodes, evaluate Auto, look up paths, query a Compose or reconstruct objects. An Auto binding is visible even if its path has never been declared.

```python
from slyme.context import Context
from slyme.inspection import inspect
from slyme.node import auto, node

task = node(lambda message: message).partial(message=auto("input.message"))
ctx = Context()
try:
    rules = ctx.get("$.inspection.tree_rules").resolve(ctx.scope)
finally:
    ctx.dispose()

graph = inspect(task, rules=rules)
objects = graph["objects"]
root = objects[graph["root"]]
assert root["type"] == "slyme.node"
assert len(root["children"]) == 5
assert any(obj.get("value") == "input.message" for obj in objects)
```

## Selecting rules

Only the caller selects rules. `$.inspection.tree_rules` holds a root-owned `ScopedCompose` of `TreeRules` contributions. Resolve it once before inspection. Inspection itself takes no Context and has no implicit defaults.

- The framework rules expand Node fields (`func`, `params`, `metadata`, `inject_ctx`, `result_to`), Auto's `value`, standard containers and Tree keys.
- Context exposes its disposal mode, children, Scope and entry definitions (`slyme.entry_def`), not stored values. A ContextView exposes its path. The two Compose implementations expose only `slyme.scoped_compose` or `slyme.shared_compose`, with no children.
- For scalars, containers and Tree keys without a Context use `COMMON_INSPECTION_TREE_RULES` from `slyme.inspection.common`. To extend a snapshot, use `TreeRules.merge((custom, rules))`. The first handler for an exact type wins. Unregistered objects are leaves.

Each object goes through `flatten_one` once. A `TreeResolver` may override dispatch but cannot require a path (`takes_aux=True`): a shared object can have multiple parents. Handlers and resolvers are ordinary synchronous Python code; keep them side-effect-free.

## Describing a type

A handler returns children and a `TreeAux`. Inspection reads two optional keys from `TreeAux.metadata`. It does not copy the metadata mapping into the graph.

| Key | Meaning |
| --- | --- |
| `type_name` (string) | Sets the record's `type`. Use a stable name shared by producers and consumers, not a Python import path. Omit it to leave `type` absent. |
| `include_value` (boolean, default `False`) | When true, `value` holds the original object, not a copy. This is independent of the type name and children. |

Return `()` as the children to describe an object without expanding it. For example, a binary format can opt into retaining bytes:

```python
from slyme.inspection import inspect
from slyme.inspection.common import COMMON_INSPECTION_TREE_RULES
from slyme.tree import TreeAux, TreeHandler, TreeRules

binary = TreeAux(metadata={"type_name": "bytes", "include_value": True})
custom = TreeRules({bytes: TreeHandler(lambda _: ((), binary), None)})
rules = TreeRules.merge((custom, COMMON_INSPECTION_TREE_RULES))
payload = b"abc"
graph = inspect(payload, rules=rules)
record = graph["objects"][graph["root"]]
assert record["type"] == "bytes"
assert record["children"] == []
assert record["value"] is payload
```

The default scalar handlers use `null`, `boolean`, `integer`, `float` and `string`. They retain the original value and return no children. Container handlers use `list`, `tuple`, `dict` and `mapping_proxy` and expose children instead of retaining the original container. Tree keys use `slyme.tree.attribute_key`, `slyme.tree.mapping_key` and `slyme.tree.sequence_key`. Framework types use names such as `slyme.node`, `slyme.auto`, `slyme.context` and `slyme.declaration`.

The caller chooses the serializer. Retaining bytes does not make them JSON-compatible. Check integer precision and non-finite floats for the target format and language. Opt into raw values only when safe to expose and retain.

## Reading the graph

`root` is an index into `objects`. An object without a handler is represented by `{}`, with no implicit type or value. A handler that returns no children produces `children: []`. Each child has two indices: `key` points to the Tree key (or its zero-based position when keys are absent), and `value` points to the child object. Both are expanded using the same rules. Shared objects and cycles reuse indices, not copies.

```python
from slyme.inspection import inspect
from slyme.inspection.common import COMMON_INSPECTION_TREE_RULES

shared = []
items = [shared, shared]
items.append(items)
graph = inspect(items, rules=COMMON_INSPECTION_TREE_RULES)
left, right, loop = graph["objects"][graph["root"]]["children"]
assert left["value"] == right["value"]
assert loop["value"] == graph["root"]
```

Traversal is breadth-first. `max_depth` counts edges from the root at depth zero. `budget` counts one unit per object and one per child edge. An edge and its targets are added together. A parent missing children carries `truncated: "max_depth"` or `truncated: "budget"`. Both limits default to `None`. Set a budget for rules that can generate unbounded output.

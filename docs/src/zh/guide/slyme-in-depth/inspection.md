# 自省

`inspect(value, *, rules, resolver=None, budget=None, max_depth=None)` 只按 [Tree 规则](./tree-in-slyme.md) 展开静态结构。它不执行 Node、不求值 Auto、不读取路径、不查询 Compose，也不重建对象。即使路径尚未声明，也能查看绑定到 Auto 的路径字符串。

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

## 选择规则

规则由调用方提供。`$.inspection.tree_rules` 对应根 Context 持有的 `ScopedCompose`，按 Scope 合并 `TreeRules` 贡献。调用前解析一次规则即可。自省本身不接收 Context，也不隐式添加默认规则。

- 框架规则展开 Node 的 `func`、`params`、`metadata`、`inject_ctx` 和 `result_to`，Auto 的 `value`，以及标准容器和 Tree 键。
- Context 展示释放模式、子 Context、Scope 和条目定义（`slyme.entry_def`），不展示存储的值。ContextView 只展示路径。两种 Compose 只展示类型 `slyme.scoped_compose` 或 `slyme.shared_compose`，没有子项。
- 不使用 Context 时，可用 `slyme.inspection.common.COMMON_INSPECTION_TREE_RULES` 描述标量、容器和 Tree 键。用 `TreeRules.merge((custom, rules))` 扩展规则快照时，同一精确类型采用第一个处理器。未注册的对象视为叶子。

每个对象只调用一次 `flatten_one`。可用 `TreeResolver` 覆盖分派，但不接受需要路径的 `takes_aux=True`，因为共享对象可能有多个父级。处理器和 resolver 是普通的同步 Python 代码，应避免副作用。

## 描述类型

处理器返回子项和 `TreeAux`。自省只读取 `TreeAux.metadata` 的两个可选键，不将 metadata 映射复制到结果图中。

| 键 | 含义 |
| --- | --- |
| `type_name`（字符串） | 设置记录的 `type`。使用生产者与消费者约定的稳定名称，不依赖 Python 导入路径。省略时记录不含 `type`。 |
| `include_value`（布尔值，默认 `False`） | 为真时，`value` 保留原始对象而不是副本。它与类型名称、是否展开子项相互独立。 |

如果只需描述对象而不展开它，子项返回 `()`。例如，为支持二进制值的格式保留字节串：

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

默认标量处理器使用 `null`、`boolean`、`integer`、`float` 和 `string`，保留原值且不展开子项。容器处理器使用 `list`、`tuple`、`dict` 和 `mapping_proxy`，只展开子项，不保留容器原值。Tree 键使用 `slyme.tree.attribute_key`、`slyme.tree.mapping_key` 和 `slyme.tree.sequence_key`。框架类型使用 `slyme.node`、`slyme.auto`、`slyme.context`、`slyme.declaration` 等名称。

序列化由调用方负责。保留字节串不代表 JSON 可以直接编码它。跨语言传递时还需检查整数精度和非有限浮点数。只有确定可以暴露和持有原始对象时才启用原值保留。

## 读取结果

`root` 是 `objects` 表的下标。未匹配处理器的对象表示为 `{}`，没有隐式类型或原值。处理器返回空子项时，记录包含 `children: []`。每个子项包含两个下标：`key` 指向 Tree 键（未提供键时使用从零开始的位置），`value` 指向子对象。两者都用相同规则展开。共享对象和循环引用复用下标，不产生副本。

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

遍历顺序为广度优先。根深度为零，`max_depth` 限制向下展开的层数。每个对象和每条子边各消耗一个 `budget` 单位，一条边及其目标一起加入结果。如果有子项被省略，父记录会标注 `truncated: "max_depth"` 或 `truncated: "budget"`。两个限制默认为 `None`。处理可能不断产生新子项的规则时，请设置预算。

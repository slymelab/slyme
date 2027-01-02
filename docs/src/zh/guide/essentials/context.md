# Context

`Context` 同时提供声明式可变数据视图与生命周期归属。每个 Context 最多有一个 parent，并绑定一个不可变 `Scope`。存储区按字段保存运行时数据，默认按 Scope 选择存储位置；共享字段在同一个存储区中只有一个槽位。读取默认沿绑定 Scope 的 显式 Identity 列表及父链顺序查找，写入则修改绑定到该 Scope 的 identity。

Context 管理父子关系，通过自身 Lifecycle 管理 effect 与释放状态。存储区管理整个根域的声明、存储和 Scope 持有记录。

普通 Context 操作在委托前检查自身 Lifecycle。释放期间可以读取，直到该 Context 完成释放，但禁止写入、声明、新增 effect 和创建子级。内部撤销和 Scope 释放检查精确的持有记录，在清理期间仍可执行。共享的存储区不采用某个调用者的生命周期状态，其他活跃 Context 可以继续使用该存储区。

每个分层字段按 Scope 保存不可变的 `ScopeBinding`，其中指定 `Identity` 和局部继承阻断；Identity 自身定义共享阻断。可变数据记录保存当前值、注册 token 和仍持有数据的 Scope。分层叶子条目负责这些记录的全部操作，写入不会暴露记录对象。Context 独立管理存储，Compose 则管理应用定义 Layer 中的可撤销登记。

存储区按路径将操作分发给条目。叶子条目检查写入模式，禁止注册覆盖本地已有值。每次注册都会创建唯一的 token，记录写入方的 Scope。撤销只移除本次注册，不会删除替代值。无论是提前调用 disposer 还是释放 Context，都由 Lifecycle 保证清理只执行一次。

分层字段的读取会遍历 Scope 父链，跳过未绑定的 Scope，并选择首个值或继承 barrier。读取不会创建绑定或缓存结果，因此下一次读取会看到后续的写入和移除。

一棵 Context 树及其可变的存储区和 Compose 对象只归属于一个线程。同步 workflow 在该线程使用它们；异步 workflow 则在一个事件循环中使用它们。这是使用约束，而不是运行时线程身份检查。worker 线程和进程应只接收普通值，并把结果返回 owner 线程后再修改 Context。

## 声明与路径 {#paths}

每个根 Context 管理自己的存储区。从 `slyme.context` 导入 `leaf` 和 `container` 构造声明，再通过 Context 声明和查询路径。任意子 Context 调用 `ctx.declare(dict)`，同一棵树上的所有 Context 都能立即看到这些声明。声明的生命周期属于调用方；调用返回的 disposer 或释放该 Context 时，只撤销自己的贡献。

**key** 是不含点的单层非空字符串，**path** 是由 key 用点连接而成的路径，如 `"user.name"`。空路径 `""` 表示根，其他路径不允许出现空段。路径只是普通字符串；`ctx.get(path)` 返回 `Any`，调用方可以标注接收值的类型。存储区校验结构角色、写入模式、存储策略和 metadata 的兼容性，不校验所存值的运行时类型。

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

嵌套 dict 声明一个容器。可用空键指定当前容器的 `container(...)`，根容器也一样。其他键的值只能是嵌套 dict 或 `leaf(...)`。声明 dict 只是输入，可以提前准备，存储区不修改它，也不追踪其身份。不同的根 Context 可以复用声明字典，但不共享存储区。

首次声明时创建条目。每个条目都持有自己的定义（声明、配置和元数据）。容器按键保存子条目，叶子持有分层或共享存储。根容器就是空路径对应的条目。沿子键访问到的条目与按完整路径查到的是同一个对象。按完整路径读取叶子时，不需要拆分路径、遍历结构树或创建绑定。`keys(path)` 按声明顺序返回**直接子键**，包括所有子容器和有可见值的叶子。`to_dict(path)` 保留容器层次，`flatten(path)` 以绝对路径字符串为键。字典类型的叶子值仍是一个整体。

传给 `ctx.declare()` 的嵌套字典可以用 `DeclarationTree` 标注。每次调用 `leaf()` 或 `container()` 返回的是单个 `Declaration`。

请用静态类型检查器验证路径、声明键和值的类型。存储区先检查键名是否含点、叶子和容器的声明位置是否正确，再依次登记。兼容声明共享条目及数据，冲突时只回滚本次贡献。按登记的逆序撤销，最后一个声明者退出时才清理条目、值与保存的绑定。根容器保留到根 Context 释放为止。相同路径重新声明后得到新条目，旧定义不会重新生效。

### Metadata

`ctx.entry_def(path)` 直接返回条目持有的只读定义 `EntryDef`。`ctx.entry_defs` 按声明顺序返回只读映射 `Mapping[str, EntryDef]`，包含根、容器和未赋值的叶子。快照固定的是路径与定义的配对，定义本身仍会随声明变化。它提供 `config`、`metadata` 和 `alive`，不保存路径或运行时值。

持有 `EntryDef` 不会延长 Context、存储区或运行时值的寿命。`alive` 反映的是是否仍有声明，而不是 Context 是否已被垃圾回收。如果未调用 `dispose()` 就让 Context 被回收，外部持有的定义仍然可读。显式释放根 Context 会使所有剩余定义失效。

```python
ctx = Context()
ctx.declare({"user": {"name": leaf()}})
entry = ctx.entry_def("user.name")
metadata = entry.metadata
for path, entry in ctx.entry_defs.items():
    print(path, entry.metadata)
ctx.dispose()
```

`entry.config` 直接返回最早仍有效声明的原配置，不做合并。`entry.metadata` 按需生成并缓存当前代表对象的只读快照；仅所有权变化时复用缓存，可见 key 或代表对象身份变化时才使缓存失效。此前取得的快照保持不变。最后一个声明撤销后，旧 entry 的 `alive` 为 false，读取 config 或 metadata 抛出 `LookupError`；此前取得的 metadata 快照仍可读取且保持原样。查询不存在的路径抛出 `KeyError`，重新声明会创建新 entry。

`leaf(metadata=...)` 和 `container(metadata=...)` 都接受字符串 key 到 `Metadata` 实例的 mapping。建议使用 `cli.option`、`docs.description` 等带应用命名空间的 key。Metadata 不改变路径的 leaf/container 角色、写入模式。

`Metadata` 是 frozen dataclass，提供显式的 `equals(other) -> bool`。默认按对象身份判断；存储区对同一对象直接接受，不调用比较。对同 key 的不同对象，只调用当前代表的 `equals(incoming)` 一次，不使用 Python `__eq__` 或 dataclass 自动生成的相等关系。可以覆盖 `equals` 接受内容等价的对象：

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

比较必须同步、纯粹、稳定，并满足自反性、对称性和传递性。等价对象对消费者必须可互换。比较只依赖不可变的输入数据，不读取或修改存储区及外部状态。框架信任这些约束，不做反向比较或全量两两比较。返回 false 表示声明冲突；抛出异常也会使登记失败。每个 entry 在一次遍历中逐项检查并登记 metadata；失败时撤销已登记的部分贡献，缓存可能失效，但此前取得的快照保持不变。后续路径失败时撤销本次声明已经登记的路径。

不同 metadata key 共存。每个 key 保存有效声明提供的原始对象，并选择最早仍有效的声明作为代表。撤销代表时直接选取下一份原始对象，不比较、不 clone；同一对象重复登记也拥有独立的声明所有权。撤销、回滚和读取 config 均不调用 `equals`。登记和撤销只更新本次声明涉及的所有权记录，并按需使 metadata 缓存失效。对单个 entry，包含 k 个 key 的声明维护开销为 O(k)，另计新增时自定义 `equals` 的成本；失效后首次读取需要 O(m) 构建包含 m 个可见 key 的快照，缓存读取为 O(1)。整次 存储操作还涉及路径遍历和最终撤销的数据清理。不同等价对象的代表身份可能随撤销改变；可用 `EntryDef` 与 metadata key 标识当前的标记位置。

`Declaration` 复制输入的 metadata mapping 并只读保存，item 保留原引用；entry 暴露的是单独缓存的只读快照。Frozen dataclass 防止属性重新赋值，但不会冻结内部 list 或 dict；实现者应保证 payload 不可变。Python 和 JS 使用相同的字符串 key、声明所有权、身份快捷判断和显式 `equals` 协议。leaf/container 配置采用固定的 `equals` 规则，不提供自定义 merge 入口；业务标记通过 Metadata 扩展。

## 读写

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

`Context(*, parent=None, scope=None, bindings=None, dispose_mode="sequential")` 建立归属和可见性。根创建自己的存储区，并在 `$` 下安装独立的框架配置；子级共享 parent 的存储区，不重复安装默认配置。`root` 是固定字段：根指向自身，子级指向同一个应用根。Context 的属性绑定不可重赋值，但声明的数据仍可修改。创建后通过 `declare()` 声明路径，再用 `set()` 赋值。所有数据访问都要求路径已声明，包括带 default 的读取和 `exists()` 检查。`set()` 只接受 `assign` 字段。

可以提前准备声明 dict。不同根使用相同输入也不共享运行时条目。同一根下已存在的子 Context 立即看到新的声明：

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

声明 fragment 并不是插件私有的查找空间。插件需要使用其他位置声明的路径时，通过 Context 解析即可：

```python
ready = ctx.entry_def("core.ready")
metadata = ctx.entry_def("core.ready").metadata

remove_plugin()
remove_core()
```

`ctx.declare()` 的 disposer 由调用方 Context 持有，也可提前调用。清理失败不阻止后续清理，多个错误汇总为异常组。再次调用只重现结果，不重复清理。声明或赋值失败后，Context 仍可使用。

`set` 只接受声明为 leaf 的路径；`keys`、`to_dict` 和 `flatten` 只接受声明为 container 的路径；`get`、`exists` 和 `delete` 接受任一角色。删除 container 会移除其后代的本地赋值和共享赋值，不会删除 路径声明或继承值。

### 同一根 Context 下的共享字段

默认使用 `scoped=True`。设为 `scoped=False` 后，每个存储区为同一有效 leaf 只保留一个槽位，
不区分 Scope。两种写入模式均可使用这一选项。不同存储区即使复用同一个
声明 dict 或 Scope，也不共享值。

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

声明共享叶子时就会创建固定的 `ScopeBinding`。所有 Scope 通过 `binding()` 看到的都是同一个对象，
首次写入前和删除值后也一样。绑定或解绑共享路径都会抛出 `ContextPathError`。
构造时若 `bindings` 包含共享路径，检查会在修改任何绑定之前失败。

`local=True` 的读取、视图和枚举都包含共享值。同一存储区内任意活跃 Context 都能覆盖或删除
共享赋值，包括通过删除 container 清除它。已有的共享注册不能被子级遮蔽。
最后一个声明撤销或根 Context 释放时会清空槽位。

### 框架配置

`context/default.py` 在根 Context 安装用于 Tree 遍历、求值和自省的 register 模式的 `ScopedCompose`。直接用 `ctx.get("$.tree.data.rules")` 和 `ctx.get("$.eval.handlers")` 访问遍历与求值配置；`$.inspection.tree_rules` 见[自省](../slyme-in-depth/inspection.md)。这些值及其默认贡献由根生命周期管理，不存在可变的进程级 registry。

这三个内置路径使用 `leaf(mode="register", scoped=False)`。隔离贡献时应保留
`ScopedCompose` 实例。用 `child = ctx.derive()` 创建子级，再调用
`ctx.get(path).bind(child.scope, ScopeBinding(blocked=True))`，不要绑定路径本身。详见 [Tree 规则](../slyme-in-depth/tree-in-slyme.md)。

### 根 container

Context 可读期间，即使没有可见值，`ctx.get("")` 也返回实时的根 `ContextView`，`ctx.exists("")` 为真。`ctx.keys("")` 和 `ctx.to_dict("")` 分别等价于不传参数的调用。新建根的 `keys()`、`to_dict()` 和 `flatten()` 包含 `$`，不会隐藏框架字段。所有已声明的容器都和根容器一样，始终存在。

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

`delete("")` 会因框架的 register 字段而在任何值被删除前报错；应删除仅含 assign 字段的业务子树。删除 container 保留声明、继承值、隔离 barrier 和 effect。通过 `set` 或 `register` 给根赋值会被拒绝，因为根是 container。

### 按路径操作

`entry_def(path)`、`set(path, value)`、`delete(path)` 和 `register(path, value)` 每次只指定一个路径。
处理多个路径时可逐项调用。每次注册都有独立的提前撤销函数；后续调用失败不会撤销先前的操作。
删除一个容器时，存储区仍会先检查所有后代的写入模式。

存储区将应用内的每个有效路径固定为 leaf 或 container 之一，Context 数据不能改变这个角色：删除 value 不会让对应路径变成 container，删除 container 的局部值也不会让对应路径可以写入 leaf value。只要任一匹配声明仍然有效，该路径的角色和写入模式就不能改变。获取容器时只查路径索引，不读取后代；查询容器内容时才需要遍历子条目。

用户提供的 mapping 始终是原子的 leaf。更深的路径属于存储区定义的 container，并不会创建运行时结构：

```python
ctx = Context()
ctx.declare({"settings": leaf(), "user": {"name": leaf()}})
ctx.set("settings", {"theme": "dark"})  # 一个以 mapping 为值的 leaf
ctx.set("user.name", "Ada")  # 一个结构 branch 和 leaf
```

对于分层字段，`local=True` 只检查 `ctx.scope` 对应的第一项 Identity；默认读取 当前 Scope 及其父链 上的有效视图。Context CRUD 不接受单独的 Scope 参数；需要在其他 Scope 读写数据时，应使用绑定到目标 Scope 的 Context。

## Context 生命周期与 Scope 查找 {#scope}

`Context.fork()`、`Context.derive()` 创建基础 `Context` 实例，`Scope.fork()`
创建基础 `Scope` 实例，不传播接收者的 Python 子类。业务扩展使用 facet 与组合。

Context 的 parent 决定生命周期归属以及共享的存储区；Scope 的 parent
决定可见性。两者独立：销毁 Context 会关闭它拥有的子级，不会关闭所有使用其 Scope 的 Context。

- `ctx.fork()` 创建共享 `ctx.scope` 的生命周期子级。
- `ctx.fork(scope=scope)` 选择已有 Scope。
- `ctx.derive()` 创建生命周期子级及继承 `ctx.scope` 的新 Scope。
- `ctx.fork(scope=scope.fork())` 选择其他可见性父级。
- `ctx.fork(scope=ctx.root.scope.fork())` 在根 Scope 下创建另一个分支，仍继承根的数据与默认配置，但不继承其他分支的局部值。

`Context(parent=ctx, scope=...)` 和 `ctx.fork(scope=...)` 指定的 Scope 必须是
`ctx.root.scope` 或其后代，不必是 `ctx.scope` 的后代。传入无关的 `Scope()` 会抛出
`ValueError`。需要独立的数据和默认配置时，请创建新的根 `Context()`。

`Scope(*, label=None, parent=None)` 不可变，最多有一个 parent。
`scope.fork(label=...)` 创建子级。`scope.find(label)` 从当前 Scope 向根查找，
不存在时抛出 `LookupError`；第二个参数可显式提供回退值，包括 `None`。
`scope.find_all(label)` 按该顺序返回全部匹配。label 按相等性匹配，无须唯一或可哈希，
也不决定 Scope 的身份。不同 Context 根不会共享 Context 数据，即使使用相同的 Scope 或 Identity 对象。

### 显式存储路由

`Identity(label=None, blocked=False)` 标识一个分层字段或一个 `ScopedCompose` 内的存储槽。
共享要求同一个 Identity 对象，而非相同 label。
`ScopeBinding(identities=(...), blocked=False)` 为目标指定有序、非空的 Identity tuple：

1. 写入、删除和注册**只作用于第一项 Identity**。
2. 读取按列表顺序查找，再继续查找父 Scope；同一个 Identity 只在首次出现的位置参与读取。
3. `Identity.blocked` 在当前 Identity 之后立即停止查找；
   `ScopeBinding.blocked` 在整个列表之后阻断父级回退。
   即使没有数据或 Identity 已经出现过，阻断仍然生效。
4. `local=True` **只检查当前 Scope 的第一项 Identity**，包含其他 Scope 通过同一存储槽写入的数据，
   不包括导入项和父级回退。

`ScopeBinding(shared)` 是 `ScopeBinding((shared,))` 的简写；
同样接受列表、生成器等 `Iterable[Identity]`，也可将它们直接作为 `bindings` 的值。
构造时只遍历一次，遇到第一个 blocked Identity 就停止。
`binding.identities` 始终为元组，`binding.identity` 是其中的写入目标。
构造时按 Identity 对象身份保序去重，并丢弃第一个 blocked Identity 之后的部分。
绑定按规范化后的序列及自身的 `blocked` 标记比较，不额外保留原始输入序列。
`ScopeBinding()` 默认创建一个私有、不阻断的 Identity。ScopeBinding 对象不可变，但可以替换 Scope 上的绑定。未绑定 Scope 的首次写入会建立私有绑定；读取不创建绑定或存储。

用 `ctx.binding(path, scope=None)` 查询已声明叶子字段（路径）的绑定，
用 `compose.binding(scope)` 查询 `ScopedCompose` 的绑定。两者只返回指定 Scope
自身的不可变绑定；未绑定时返回 `None`，不向祖先查找，也不创建存储。
Context 默认使用 `ctx.scope`，始终查询自己的存储区。绑定可以在首次写入前就已存在，
也可以在最后一个值或 Layer 被移除后保留。

`ctx.identities(path, scope=None, *, local=False)` 按读取顺序遍历已声明叶子字段的 Identity，
包括尚未赋值的项。默认使用 `ctx.scope`，也可传入其他 Scope，甚至是已没有活跃 Context 的 Scope。
查询不会创建绑定或持有数据。共享字段始终只返回固定的 Identity。

`ctx.bind(path, binding)` 只修改当前 Scope 中一个分层叶子字段的绑定。
要配置 `ScopedCompose` 的贡献层，请直接调用 `compose.bind(ctx.scope, binding)`，这不会替换 Context 中的值。
直接传 Identity 等价于 `ScopeBinding((identity,))`。
构造 Context、调用 `fork()` 或 `derive()` 时可传入 `bindings={path: binding}`。
键只能是路径字符串，不能是 Compose 对象。所有路径和绑定都通过检查后才会应用。
如果 facet 创建时就需要特定贡献层，先用 `scope = ctx.scope.fork()` 创建 Scope，
调用 `compose.bind(scope, binding)`，再用 `ctx.fork(scope=scope, facet_factory=...)` 创建子级。
根 Context 先声明框架路径，再应用绑定，然后写入默认值，最后创建 facet。
`ctx.derive()` 等价于 `ctx.fork(scope=ctx.scope.fork())`。要指定 Scope，请用 `fork()`。
两种 `bind` 都是赋值操作，不返回撤销函数。
`ctx.bind("x", None)` 移除本地绑定，恢复父级查找。共享该 Scope 和存储区的 Context 都会看到修改，
释放调用方不会撤销修改。旧值不迁移；最后一个保留该 Identity 的 Scope 释放它时，数据随之释放。
每个目标使用独立的列表，因此不同字段可以明确选择不同的优先级：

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
assert agent.parent is feature  # 生命周期 owner
assert agent.scope.parent is root.scope  # 可见性 parent
assert agent.to_dict("settings") == {"mode": "fast", "timeout": 45}
agent.set("settings.timeout", 60)  # 写入私有的第一项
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

未列出的字段只从选定的 parent 继承，不从导入 Identity 的来源继承。
导入某个字段不会隐式导入提供方的其他字段、Scope 祖先或生命周期。
使用 `ScopeBinding(blocked=True)` 阻断目标的全部回退；
若要直接写入共享存储，将共享 Identity 放在第一项或单独传入。

数据清理不会重置绑定配置。保留的 Scope 仍保有其有序列表和阻断规则，已释放的值不会复活。
显式绑定保留其可达的数据槽，直到该 Scope 没有 viewer；这不会延长注册项或外部资源的生命周期，
它们仍由原来的精确 disposer 撤销。最后一份 路径声明撤销后，该字段的绑定会被清除。
这些规则表达可见性，不是安全边界。

可重载插件应使用自己的 Context 管理声明、注册、贡献和清理。dispose 不会撤销对共享
assign 值的任意写入、对象修改或文件与网络副作用。复用 Identity 会共享仍被保留的数据；
使用新 Identity 作为第一项可以隔离新写入。资源的所有权必须覆盖全部消费者。

## 可撤销的局部绑定

字段声明为 `mode="register"` 后才能使用 `register()`；绑定的 identity 尚无值时允许注册。调用它的 Context 拥有这次安装并在 dispose 时撤销；返回的幂等 disposer 可用于提前移除：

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

继承的值可以被 child Scope 的注册遮蔽。共享同一局部 identity 的 Context 不能注册多个相互竞争的值，必须先撤销已有注册再安装新值。`set()` 和 `delete()` 都拒绝 `register` 字段，即使当前没有局部值；删除 container 时，只要任一后代是 `register` 字段，整个操作都会被拒绝。`assign` 字段则拒绝 `register()`。这些模式约束绑定的修改方式，不限制所存对象自身是否可变。

分层字段的注册撤销前，写入它的 Scope 必须保留同一个首项 Identity。这一约束适用于共享该 Scope 和存储区的所有 Context，包括 `fork(bindings=...)`。解绑或将首项 Identity 移到后备位置都会引发 `ContextPathError`。写入方可以调整后备 Identity 和 `blocked`；共享该 Identity 的其他 Scope 仍可解绑或换绑。

Context 在应用绑定前会对整批绑定做一次检查。存储区的修改操作不支持重入。操作完成前，迭代器和对象析构回调不得修改同一存储区，即使通过其他 Context 也不行。Slyme 不对此做运行时检查。

注册清理针对最初的叶子条目、Identity 和 token，而不是该路径当前的声明。即使外部仍持有 disposer，撤销最后一份声明也会清空叶子的存储。对于分层字段，最后一个持有某个 Identity 的 Scope 退出时，也会清空该 Identity 的数据。

## 注册能力 {#capabilities}

函数、Node 和服务对象都可以存入 register 模式字段。通过显式路径获取后，按其正常参数调用。查找遵循访问方 Context 的 Scope；所存值保持原有身份，不会自动绑定或执行。可以用一个 sequential 子 Context 同时管理声明和注册，释放时先撤销值，再撤销声明。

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

局部操作使用普通函数；需要参数绑定、Auto 或高阶组合时再使用 Node。调用注册的 Node 时，先通过 `task = child.get(task_path)` 获取，再调用 `task(child, **overrides)`。Context 字段通过 `get()` 访问，不会变成对象属性。

## Effect 与 dispose

`Context.state` 和 `Lifecycle.state` 是只读字符串：`active`、`dispose_pending`（祖先开始释放后，等待轮到自身清理）、`disposing` 或 `disposed`。读取状态不会启动清理，释放后仍可访问。

`ctx.effect(setup)` 管理一次 setup 及其 cleanup。同步 setup 立即运行，并返回提前 disposer；如果 setup 返回 awaitable，`effect()` 则返回一个解析为 disposer 的 awaitable。两种情况统一使用 `await await_result(ctx.effect(setup))`。异步 setup 在启动前就已登记归属：即使调用者没有等待注册，owner 释放时也会等待 setup，再执行其 cleanup。使用取得的资源前必须等待 setup；如果 setup 在返回 cleanup 前失败，部分资源的回滚仍由 setup 自己负责。

parent 会强引用并拥有子 Context。每个 Context 按登记逆序调用直接拥有的 disposer。`dispose_mode="sequential"` 等待每项结束后再调用下一项；`"batch"` 先调用所有项，再一起等待异步结果。构造、`fork()` 和 `derive()` 均独立默认使用串行策略。嵌套分组和共享等待参见[生命周期](./lifecycle.md#清理分组)。`dispose()` 立即执行同步清理；全部完成时返回 `None`，否则返回用于完成剩余异步清理的 awaitable。两种情况统一使用 `await await_result(ctx.dispose())`，其中 `await_result` 从 `slyme.execution` 导入。异步 continuation 在被等待时才调度；丢弃返回值会让释放停留在未完成状态。一旦调度，清理 task 不会因等待者取消而取消。提前 effect disposer 采用相同的完成协议。清理失败不会跳过其余项目，最后抛出异常组，只按登记逆序保存失败，不依赖完成顺序；重复调用共享完成结果、重现最终失败，不会重复清理。已释放的 Context 拒绝后续数据及生命周期操作。

`dispose()` 会在执行任何 cleanup 前，同步禁止整棵所属 Context 子树的修改，包括新增 effect 和子 Context。修改检查只读取接收调用的 Context 自身状态，不受生命周期深度影响。每个 Context 在自身释放完成前仍可读取。尚未轮到清理的子 Context 仍可提前 dispose；已经开始的清理保留原来的共享完成结果。所属子树之外的 Context 即使共享或继承其 Scope，仍可修改。这不会取消正在运行的 Node task，也不会冻结 Context 值中存储的对象。

setup 和 cleanup 不得重入释放自身、所属 Context 或其祖先，也不得等待包含自身的释放操作。这些调用不受支持，Lifecycle 不检测此类重入或等待环。应通知外部协调者执行释放。独立任务可以在 setup 或 cleanup 尚未结束时释放 owner：释放会等待该操作，而该操作不能反过来等待释放。释放期间，尚未完成的 setup 可以完成资源获取并返回 cleanup，但不能新增 Context 修改或注册。

dispose Context 后，它会从 当前 Scope 及其父链 中每个 Scope 的 viewer 集合移除，但不会解除或销毁 `ctx.scope`。通过 `set()` 安装的值，只要同一应用根内仍有活跃 Context 能看到对应的 Context-binding identity，就会继续存储；通过 `register()` 安装的值还会在 owner Context 或其精确 disposer 执行时移除。Compose entry 同样保留到各自的精确 disposer 执行。数据仍然可见并不保证值中的外部资源仍处于打开状态：拥有该资源的 effect 可能已经关闭它。资源所有权应覆盖每个可能使用它的 Context，并且调用方应确定性地 dispose 子 Context，而不是依赖垃圾回收。

分层字段按 identity 记录仍被观察的 Scope，最后一个 viewer 退出时会清除其值，无须扫描无关的 Scope 绑定。直接复用仍被持有的 Scope，或将它作为祖先使用，都会重新登记 viewer 并保留原有 identity 绑定；已经清除的值不会恢复。

每个存储区以 Scope 为弱键保存 usage 记录，包含 Context viewer 集合和已绑定的路径集合。只有写入或绑定分层叶子时才会登记路径，解绑时移除该路径。删除 container 时先校验所有后代的写入模式，再对选中的每个 leaf 执行一次删除，不依赖 viewer 索引。删除值保留索引条目、identity 持有关系和隔离 barrier。最后一个 viewer 退出时释放 identity 持有关系，但保留 Scope 的绑定历史。撤销最后一份声明时，存储区会清除相关绑定，并从活跃 Scope 的索引中移除该路径。

复用已释放的 Scope（包括作为祖先）时，只按记录的路径查找叶子，恢复仍然存在的 identity 持有关系，不扫描存储区，也不枚举弱键。此时也会移除 Scope 闲置期间已失效的路径记录。同路径重新声明会创建不同的 entry，不继承旧绑定。已经清除的值不会恢复。数据 binding 不保证清理顺序；需要有序清理的依赖应由 effect 管理。

Scope viewer 和 binding identity 直接使用集合记录持有者。Context dispose 会移除自己的 viewer 登记，再释放各个 binding 中不再被观察的 Scope；最后一个绑定的 Scope 退出时，移除 identity 及其数据。这些内部登记不为每个成员分配撤销回调。某项清理失败不会阻止其余 binding 和 Scope 的清理，后续调用 Context dispose 会重现最终失败。如果归属项清理和 Scope 释放都失败，Scope 释放的异常会向外传播，先前的清理异常保留在它的 `__context__` 中。

## Compose

`Compose[P, Q, R]` 是结构化协议，不是构造器。它只规定两个方法：
`register(*args, **kwargs)` 的参数由 `P` 描述，返回撤销函数；
`resolve(*args, **kwargs)` 的参数由 `Q` 描述，返回 `R`。
根据贡献的可见范围选择具体实现：

- `ScopedCompose` 为每个活跃 Identity 保存一层。`factory(init)` 接收
  `ScopedLayerInit`，通过 `init.identity` 获取写入目标。调用
  `tools.register(scope, "read")` 时，Layer 收到唯一的 `ScopedRegistration`，
  其中保留注册时的 `scope` 和 `binding`。
- `SharedCompose` 调用 `factory(init)` 为所有调用方创建同一层，
  传入的 `ComposeLayerInit` 不包含 Identity。直接调用
  `tools.register("read")`，Layer 收到的 `ComposeRegistration` 只标识本次登记，
  不包含 Scope 或绑定。只读属性 `tools.layer` 在没有登记时为 `None`。

`ScopedLayerInit` 继承 `ComposeLayerInit`。接受基础类型的工厂可供两种实现复用；
需要 `init.identity` 的工厂只适用于 `ScopedCompose`。

Layer 只需实现同步的 `register(registration, /, *args, **kwargs)`，
返回精确撤销本次贡献的同步函数，不必继承 `ComposeLayer` 协议。
接受基础 token 的 Layer 可供两种实现复用；要求 `ScopedRegistration` 的 Layer
只能用于 `ScopedCompose`。其余业务参数、索引和排序由 Layer 决定。
固定依赖可由 factory 闭包提供，跨层检查放在外层操作中。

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

两种构造器都要求传入 `factory` 和 `query`。
`compose.resolve(*args, **kwargs)` 调用 `query(compose, *args, **kwargs)`，
不保留任何关键字。示例中的 `collect` 接收 Scope 和 `local`，而
`collect_shared` 不需要额外参数。临时使用其他查询时，直接调用
`other_query(compose, ...)`。

`ScopedCompose` 提供三种读取方式：

- `identities(scope)` 按查找顺序返回 Identity，包括尚无登记的项。
  先展开当前绑定，再查找父 Scope，按首次出现的顺序去重，遵循 Identity
  和绑定的阻断规则。`local=True` 只选当前 Scope 的第一项。
- `layer(identity)` 直接按 Identity 查找 Layer，不存在时返回 `None`。
- `layers(scope)` 返回惰性、单次遍历的迭代器，按查找顺序跳过空层。
  再次遍历时重新调用即可。不传 Scope 时，`identities()` 和 `layers()`
  分别枚举所有活跃层的 Identity 和 Layer。`local=True` 需要提供 Scope。
  这些读取都不会创建绑定或 Layer。

不要在查询迭代期间修改 Compose 的结构。调用 handler 前先保存所选 handler 的快照。快照持有对象，但不会延长其外部资源的生命周期。通过 Layer 自己的接口检查业务数据；Compose 不会从仅保存聚合结果的 Layer 重建原始值。

每次成功登记都保留唯一 token，`ScopedCompose` 还会保留来源 Scope，直到精确撤销。Compose 返回 `once()` 包装的 disposer，负责移除登记记录，在最终登记退出时移除层，再调用 Layer disposer。Layer disposer 不需要另行包装 `once()`。层的清理依据是登记存活状态，而不是层的大小、计算结果或真假值；`len(compose)` 返回活跃登记数量。拒绝登记时必须保持层数据不变。登记应通过 Compose，不要直接调用查询返回的 Layer 的 register。Layer 登记和撤销不得显式重入所属 Compose 的修改操作，框架不对任意层内修改提供事务回滚。清理失败会抛给调用方；重复调用 disposer 重现同一错误，但不重试清理。

在 `ScopedCompose` 上，`compose.bind(scope, binding)` 直接替换指定 Scope 的绑定，传入 `None` 移除绑定。已有注册仍归原 Identity；撤销只清理原注册。

`ctx.effect(lambda: ctx.get(path).register(target_scope, value))` 通过 `ctx.scope` 获取 `ScopedCompose`，显式选择登记层，并负责撤销，即使 target_scope 与它无关。Context 叶子被替换后，disposer 仍指向原 Compose。直接调用 compose.register 时由调用方负责所有权。子 Context 可以在相同路径登记另一个 Compose，获得独立集合。

## 结构化操作与投影

Context 处理路径和值；Tree 投影由 Tree 工具和 Node 完成。
路径列表直接使用 `[ctx.get(field) for field in fields]`；任意结构可以使用当前的数据 Tree 规则：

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

仅读取局部值时，传入 `lambda field: ctx.get(field, local=True)`。
纯读取保留原始值，包括 awaitable。`eval_tree` 要求每个叶子都有求值器；默认将字符串作为路径读取并等待结果，也会执行 Node，不能用它替代纯读取。
Node 返回值投影使用 `.to(...)`；显式赋值可以遍历 Tree 并逐项调用 `ctx.set(path, value)`。
Context 不再提供 `extract/update_tree`。

`ContextView` 只提供 `get/exists/keys/to_dict/flatten`，用于读取和自省子树。它仅保存 Context 与路径前缀并转发读取，不独立管理数据、Scope 或生命周期操作。只读属性 `context` 和 `path` 暴露所属 Context 与绝对路径（根路径为空字符串），释放后仍可访问，但不能据此读取已释放的数据。View 不依赖 Tree 配置。

`Context.flatten(path=None, *, local=False)` 接受字符串指定的 container 路径，省略时选择根。ContextView 的 `flatten()` 将自身前缀转发给这个方法。两者都返回绝对路径字符串，不复制 leaf value。

对于已声明的容器，`exists()` 始终为真，`get()` 始终返回实时视图，`default` 和 `local` 都不影响这一查询。视图不会记住获取时传入的 `local`；每次读取时可以独立选择可见范围。`keys()` 和 `to_dict()` 保留空容器，`flatten()` 只包含有可见值的叶子。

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

`to_dict()` 将可见 Context leaf 投影为嵌套的普通字典，适合展示或序列化；在不同存储区之间，该投影无法区分以 mapping 为值的 leaf 与内容相同的嵌套 Context 路径。`flatten()` 则返回准确的 `dict[str, Any]` 可见 leaf 映射：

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

两者默认解析绑定 Scope 的 Identity 列表与父链上的有效视图，也都接受 `local=True`。`ContextView` 只接受相对字符串路径；空字符串表示 View 自身，也是 `keys()` 和 `to_dict()` 的默认路径。绝对路径直接交给 Context 查询。View 的 `flatten()` 仍返回以存储区绝对路径为键的字典。两种方法都不会复制 leaf value。
创建新根并声明所有被复制的路径后，遍历 `ctx.flatten("app").items()`，逐项调用 `snapshot.set(path, value)` 物化值；这里选择 `app` 等业务子树，复制的字段必须全部采用 `assign` 模式；整根 flatten 还包含 register 模式的框架配置。
`register` 字段需要在新 owner 上显式调用 `register()`，快照不会转移所有权。

复制 Compose 值会共享同一实例，但不会转移登记的所有权。
对于 `ScopedCompose`，新根默认使用新的 Scope，看不到在原 Scope 上的登记。
显式复用原 Scope 可以恢复可见性，但两个根的 Context 存储区仍然独立。
对于 `SharedCompose`，无论使用哪个 Scope，看到的都是同一层。

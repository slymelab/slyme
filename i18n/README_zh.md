<div align="center">
  <img src="https://raw.githubusercontent.com/slymelab/slyme/main/assets/images/logo.jpg" alt="Slyme Logo" width="200" style="max-width: 50%;" />

  <p><em>SLYME Lets You Mold Everything.</em></p>

  <p>
    <a href="https://pypi.org/project/slyme/"><img src="https://img.shields.io/pypi/v/slyme.svg?label=PyPI" alt="PyPI version"></a>
    <img src="https://img.shields.io/badge/python-3.10%2B-blue" alt="Python version" />
    <a href="https://slymelab.github.io/slyme/"><img src="https://img.shields.io/badge/docs-latest-blue.svg" alt="Documentation"></a>
    <a href="https://github.com/slymelab/slyme/blob/main/LICENSE"><img src="https://img.shields.io/github/license/slymelab/slyme" alt="License"></a>
  </p>

  <p>
    <a href="https://github.com/slymelab/slyme/blob/main/README.md">English</a> |
    <b>简体中文</b>
  </p>
</div>

## 关于 Slyme

Slyme（发音为 /slaɪm/）是一个高度可组合的函数式执行框架。它使开发者能够基于简单、可复用的函数无缝构建任意复杂的执行流程，无需掌握繁琐的 API 或语法。

无论是构建复杂的 LLM 流水线、执行 DAG，还是创建通用的数据处理流程，Slyme 都提供了结构化、函数式且深度符合 Python 习惯的基础。

`auto(tree)` 显式标记需要求值的参数绑定，在每次调用时求值已注册叶子并重建 Tree 容器，包括只有普通值的容器。普通叶子和 evaluator 返回值保持原对象 identity；非 Auto 参数直接传递。`eval_tree(ctx, tree)` 提供相同的求值行为。

Tree handler 和 Auto evaluator 按精确类型匹配，子类需要显式注册。遍历工具位于 `slyme.tree`。

新代码请从 `slyme.tree` 和 `slyme.execution` 导入。旧路径 `slyme.utils.tree`
（包括 `core`、`common`）和 `slyme.utils.execution` 仅作为兼容重导出，
将在 **0.3.0 完全移除**。
导入这两个旧路径会发出 `DeprecationWarning`。
`slyme.utils.exception` 和 `slyme.utils.warning` 保持不变。

`slyme.inspection.inspect(value, tree_rules=...)` 返回可配置原值保留类型的内存结构与同步观测图，
支持共享对象、循环引用和自定义 Tree rules，不执行 Node 函数体。
`slyme.context.inspection` 中的 `resolve_inspection_options(ctx)` 可通过 `**options` 提供分层配置。
详见[自省文档](../docs/src/zh/guide/slyme-in-depth/inspection.md)。

推荐 `slyme.node` 的 `node/auto` 和 `slyme.context` 的 `ref` 作为常用函数入口。`Node/Ref` 保留用于类型标注与显式构造，Auto 标记类为内部实现；`Node` 的公开配置只读，通过 `partial/replace` 派生新对象。

Node 对象只保存传入的关键字绑定。函数原生默认值在实际调用时生效；`node(ctx, **kwargs)` 在 Auto 求值前为本次调用覆盖已保存的绑定。使用 `get` 或只读 `params` 读取绑定，通过 `partial(**params)` 派生新的 Node。

## 安装

Slyme 需要 **Python 3.10+**。您可以通过 pip 直接安装：

```bash
pip install slyme
```

*（注意：Slyme 非常轻量，其唯一的主要依赖是 `typing_extensions`。）*

## 快速开始

`@node` 默认适配不接收 Context 的原生函数；需要 Context 时显式使用 `@node(inject_ctx=True)`。
Node 始终通过 `task(ctx, **params)` 调用。`.to(ref_or_tree)` 可选择将成功结果写入 Context，
并返回原始结果；条件写入和中间状态仍使用显式 Context 操作。

以下示例使用 `@node`、高阶 Node 和组装图的普通函数构建简单的执行流水线：

```python
from time import time
from collections.abc import Callable
from slyme.context import Context, Ref, Schema
from slyme.node import node, AnyNode, auto, wrap


R = Schema(
    {
        "input": {
            "articles": Schema.leaf(),
        },
        "output": {"responses": Schema.leaf()},
    }
)


# 1. 定义执行节点
@node(inject_ctx=True)
def llm_api(ctx: Context, /, *, prompts: list[str], responses: Ref[list[str]]):
    responses_ = [f"Response to the prompt: {prompt}" for prompt in prompts]
    ctx.set(responses, responses_)


# 2. 定义产生值的节点
@node(inject_ctx=True)
def format_prompts(ctx: Context, /, *, articles: list[dict]) -> list[str]:
    return [
        f"Summarize: {article['title']}. Content: {article['content']}"
        for article in articles
    ]


# 3. 定义中间件包装器（例如性能计时）
@node(inject_ctx=True)
def timing(ctx: Context, /, *, wrapped: AnyNode, prefix: str):
    start_time = time()
    result = wrapped(ctx)
    end_time = time()
    print(f"[{prefix}] Finished successfully in {end_time - start_time:.4f} seconds.")
    return result


# 4. 在构建时组装流水线
def build_pipeline() -> AnyNode[None]:
    return wrap(
        timing.partial(prefix="LLM API Call"),
        llm_api.partial(
            responses=R.resolve("output.responses"),
            prompts=auto(
                format_prompts.partial(articles=auto(R.resolve("input.articles")))
            ),
        ),
    )


# 5. 在运行时执行
if __name__ == "__main__":
    ctx = Context()
    ctx.declare(R)
    ctx.set_many(
        {
            "input.articles": [
                {"title": "Article 1", "content": "Content 1"},
                {"title": "Article 2", "content": "Content 2"},
            ]
        }
    )
    build_pipeline()(ctx)
    print(ctx.get(R.resolve("output.responses")))
```

类型化 API 通过类型注解约束参数和回调类型，包括同步／异步回调及 `Literal` 选项；请使用静态类型检查器检查这些调用。Slyme 在运行时检查动态 Schema 声明、结构冲突和生命周期约束。可复用的 Node 图通过普通 Python 函数组装。

执行或清理可能异步时，从 `slyme.execution` 导入 `await_result`，使用 `await await_result(task(ctx))` 和 `await await_result(ctx.dispose())`。需要在同一个函数中组合两种模式时，使用同模块的 `@continuation` 并 yield 这些调用。纯同步应用仍可直接调用 `task(ctx)` 和 `ctx.dispose()`。

`wrap(outer, inner, task)` 等价于 `outer.partial(wrapped=inner.partial(wrapped=task))`。各层控制紧邻内层的调用，默认不创建作用域或转发参数。先绑定目标业务参数再组装，返回类型取决于外层 Node。

需要混合执行时，编写普通生成器并传给 `slyme.execution` 的 `run()`。每个 `value = yield operation()` 都可以接收同步或异步结果。驱动器同步执行到第一个被 yield 的 awaitable，再返回尚未调度的异步剩余流程。循环、分支和 `try/except/finally` 留在生成器内。返回模式不确定时，使用 `await await_result(run(generator))`。驱动器不调度 task、不汇总错误，也不拥有资源生命周期。

Auto 独立管理全部完成后汇总的求值策略，Context 独立管理递归 LIFO 清理。两者都通过异常组报告失败，不提供部分成功结果。Auto 按输入索引排列错误，Context 按清理执行顺序排列错误；正常返回的异常对象仍是普通数据。Node 原样传播原始异常和异常组。

`slyme.utils.exception.exception_group(message, excs)` 将非空异常序列组成异常组，同一模块导出 `ExceptionGroup` 和 `BaseExceptionGroup` 供捕获异常组。Python 3.11+ 使用原生异常组；Python 3.10 使用提供 `message` 和有序 `exceptions` 的简单兼容类，不支持 `except*`、子组操作或分组堆栈显示。仅包含 `Exception` 的组可以被 `except Exception` 捕获；包含取消或其他非 `Exception` 异常的组则不会被捕获。

## Context 生命周期、Scope 可见性与 Compose

把函数、Node 或服务对象注册到已声明的 register 模式字段，通过类型化 Ref 获取后显式调用。能力相关的声明、注册和清理由所属的子 Context 管理。参见[注册能力](../docs/src/zh/guide/essentials/context.md#capabilities)。

使用 `schema.resolve_entry(path)` 查询单个字段，通过 `schema.entries` tuple 枚举 root、container 和 leaf entry。公开的 `RefEntry` 提供 `ref`、`config`、缓存的只读 `metadata` 快照和 `alive`。仅可见 key 或代表对象身份变化时使缓存失效，读取时按需生成新快照，旧快照保持不变。 Metadata 默认按身份兼容，不同对象使用显式 `equals` 判断等价；比较必须纯粹、稳定，满足等价关系。每个 key 使用最早仍有效的原始贡献作为代表，撤销时直接切换，不比较、不 clone。Schema 只声明角色、写入模式和辅助信息；值的静态类型由 `Ref[T]` 表达。`RefLeafConfig` 和 `RefContainerConfig` 只存角色与写入模式，`RefConfig` 是两者的联合类型。`Schema.leaf/container` 返回分别携带 config 与 metadata 的 `RefDeclaration`。这些类型均由 `slyme.context` 导出。

`set` 和 `delete` 修改单个本地路径。`set_many` 和 `delete_many` 会在应用修改前校验整个批次；预检失败时 binding 保持不变，实际应用修改时发生的失败不会触发回滚。

`Schema.leaf()` 默认使用 `mode="assign"`，允许 `set()`/`delete()`；声明 `mode="register"` 后，改用 `ctx.register(ref, value)` 及其 disposer 撤销。两种模式互不允许对方的写入操作。删除 container（包括 `ctx.delete("")`）时，任何 `register` 后代都会使操作在修改数据前报错。模式约束的是绑定，而不是所存对象是否可变。

Context 根持有实时 `Schema` 引用，并拥有应用数据存储与生命周期树。每个 Context 最多有一个 parent，并绑定一个不可变 `Scope`。`Context.fork()` 创建由当前 Context 管理的子 Context，默认共享当前 Scope；需要独立的局部可见身份时，应传入 `scope=ctx.scope.fork()`。`Scope.fork()` 创建单 parent 子级，`Scope(parent=...)` 显式选择父级。每个字段或 Compose 可通过 `ScopeBinding((local, shared, fallback))` 指定有序 Identity 列表：第一项负责写入，读取依次查找列表及父 Scope，同一 Identity 只在首次出现时参与读取。`local=True` 只读取第一项。Identity 的 `blocked=True` 在该项之后停止查找；ScopeBinding 的 `blocked=True` 在列表之后阻断父级回退。`Compose.derive(scope_parent=..., binding=...)` 与 `Compose.derive_many(scope_parent=..., bindings=...)` 创建配置好的 Scope，不管理生命周期。`ctx.derive(scope_parent=..., bindings=...)` 同时创建生命周期子级；省略 scope_parent 时继承当前 Scope，显式 `scope_parent=None` 创建独立 Scope。绑定值可为 ScopeBinding、Identity 或 Iterable[Identity]；直接传 Identity 等价于 `ScopeBinding((identity,))`，默认 `ScopeBinding()` 创建一个私有且不阻断的 Identity。Scope 与绑定均不可变。`effect()` 管理同步或异步 setup 和 cleanup，`register()` 与 `declare()` 管理同步注册清理。`dispose()` 在同步完成时返回 `None`，否则返回剩余清理的 awaitable。两种情况统一使用 `await await_result(ctx.dispose())`，其中 `await_result` 从 `slyme.execution` 导入。一棵 Context 树及其可变的 Schema 和 Compose 对象只归属于一个线程；异步执行时也只归属于一个事件循环，框架不会通过线程身份检查主动执行这一约束。worker 线程或进程应只接收普通输入值，并把结果返回 owner 线程后再修改 Context。注册操作会返回可用于提前移除的精确 disposer：

```python
from slyme.context import Compose, Context, Schema


class ValueLayer(dict):
    def register(self, registration, /, value):
        self[registration] = value

        def dispose():
            del self[registration]

        return dispose


R = Schema({"hooks": Schema.leaf(mode="register")})
root = Context()
root.declare(R)
hooks = Compose(
    factory=lambda _: ValueLayer(),
    query=lambda layers: tuple(value for layer in layers for value in layer.values()),
)
root.register(R.resolve("hooks"), hooks)
agent = root.derive(scope_label="agent")

root.effect(lambda: hooks.register(root.scope, "root"))
agent.effect(lambda: agent.get(R.resolve("hooks")).register(agent.scope, "agent"))
assert hooks.resolve(agent.scope) == ("agent", "root")

agent.dispose()
assert hooks.resolve(root.scope) == ("root",)
root.dispose()
```

`Compose(*, factory, query=None)` 为每个活跃 Identity 创建一个应用定义的 Layer。`ComposeLayer` 协议只要求同步的 `register(registration, /, *args, **kwargs)` 方法，返回同步 disposer，不要求继承该协议。`factory(init)` 接收 `ComposeLayerInit`，其 `init.identity` 是写入 Identity，registration 携带登记时的 Scope 和 ScopeBinding，业务参数原样转发；由 Compose 保证每个 Layer disposer 至多执行一次，并管理登记记录和空层清理。`resolve(scope, query=None)` 使用默认或本次指定的查询函数；`layers(scope=None, local=False)` 惰性返回 Layer，不传 Scope 时返回全部活跃层。最后一次登记撤销后回收层，与层的计算结果是否为空无关。默认 Tree/Eval 层禁止在相同 Identity 内重复登记 class；覆盖继承的 handler 需要独立层。

Scope viewer、共享的 Context-binding identity 和 Schema 声明直接记录持有关系。内部登记和清理方法负责移除空的持有记录及其数据；Compose 按唯一 token 移除登记，并在最终登记撤销后删除层。只有向调用方提供显式撤销能力的操作才返回 disposer。后续登记可以复用 Scope 或 identity，但不会恢复已清除的数据。

释放开始时，会在执行任何 cleanup 前禁止整棵所属 Context 子树的修改。每个 Context 在自身释放完成前仍可读取；子树之外的 Context 即使共享 Scope，也不受影响。

## 核心优势

**原生 Python 开发体验：** 消除了繁重的面向对象样板代码。您只需掌握基本的 Python 函数和原生数据结构（字典、列表、元组）即可快速上手。

**无限可组合性：** 通过完全解耦构建任意复杂的执行流程。得益于 Tree 增强，节点 containment 关系可以直接通过原生 Python 结构表示。

**显式生命周期与可见性：** Context 提供单 parent 的生命周期归属，Scope 提供独立的 单父继承与按字段导入的可见性。每个 Context 路径、结构角色和写入模式都由共享 Schema 声明；`flatten()` 暴露可见的 Ref 到 value 映射，`Compose` 则沿 Scope 层次管理有序、可撤销的组合值。

**无缝协作：** 高度解耦的节点通过显式 Context 路径与 Compose 对象通信。这允许团队独立开发功能并编写单元测试，减少“胶水代码”和深层系统耦合。

## 文档

要深入了解 Slyme 的架构，包括 Context 管理、依赖注入和 Node 生命周期，请参阅我们的官方文档站点。

**👉 [阅读 Slyme 官方文档](https://slymelab.github.io/slyme/)**

## 许可证

本项目采用 [MIT 许可证](../LICENSE)。

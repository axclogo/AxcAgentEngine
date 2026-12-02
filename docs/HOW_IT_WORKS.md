# 一次运行是怎样完成的

[快速开始](GETTING_STARTED.md) · [公开方法、返回和异常](SDK.md) · [架构边界](ARCHITECTURE.md)

先区分两个结果：`await agent.run(...)` 返回一次对话的最终文本；`await host.tasks.execute_task(...)` 返回任务记录。任务只有通过宿主独立验收，状态才是 `accepted`。模型说“完成了”、事件为 `DONE`，都不能代替任务验收。

## 先认识这些对象

| 名词和类型 | 它是什么 | 谁创建、持有 |
| --- | --- | --- |
| `Host` | 一个应用的 Agent 容器：装配插件、加载模板、管理已加载实例和运行 | 宿主调用 `create_host` 创建，最后 `await host.close()` |
| `AgentTemplate` | 经过校验的 YAML 配置，还没有绑定模型和运行期资源 | `host.load_agent_template(path)` 返回 |
| `Agent` | 已绑定模型、工具和行为插件，可以处理输入的实例 | `await template.instantiate(models=...)` 返回，并登记到 Host |
| `Session` | 同一 Agent 下一个命名会话的消息历史 | 给 `run` / `stream_run` 传入 `session_id`；`None` 表示不使用命名会话 |
| run | 一次运行，拥有独立轮次预算、取消状态、用量、输入收件箱和 `run_id` | 每次运行创建；可用 `RunOptions(run_id=...)` 指定可追踪 ID |
| `Checkpoint` | 一次运行在明确边界保存的恢复快照 | 宿主提供 `checkpoint_store` 后，由执行流程写入 |
| 工具调用 | 模型提出的一次结构化操作，含名称、参数和调用 ID | 插件公布工具，执行链校验权限、参数、审批后调用 |
| `InteractionChannel` | 单次运行的人工交互通道，请求和回复按请求 ID 配对 | 宿主创建后通过 `RunOptions` 注入，UI 消费请求并回复 |
| `TaskContract` | 要完成什么、依据哪一版需求、输出格式和如何验收 | 宿主明确构造并提交；不能用提示词替代 |
| `TaskRecord` | 任务的持久状态、各次尝试、效果记录和验收结果 | `host.tasks` 返回，宿主据此决定下一步 |

一个 Host 可以加载多个 Agent。一个 Agent 可以有多个 Session；一个 Session 先后发生多个 run。一个持久任务可能有多次尝试，各次尝试有自己的 run。任务不是对话的别名。

## 从创建到关闭

```mermaid
flowchart TD
    A[create_host 装配宿主] --> B[load_agent_template 读取并校验 YAML]
    B --> C[await instantiate 绑定模型与插件资源]
    C --> D[run 或 stream_run 接收输入]
    D --> E[保留运行 ID 与会话执行位]
    E --> F[恢复或读取历史并调用开始钩子]
    F --> G{策略决定下一步}
    G -->|调用模型| H[变换消息 / 上下文预算 / pre_llm_call]
    H --> I[模型返回文本或工具请求]
    I --> J[post_llm_call 记录用量]
    J --> K{是否有工具调用}
    K -->|有| L[参数 / 权限 / pre_tool_call / 人工审批]
    L --> M[登记写入意图并执行工具]
    M --> N[post_tool_call / 工具结果 / 检查点]
    N --> G
    K -->|无| O[完成钩子 / 保存历史与终态]
    G -->|计划或重规划| P[POR 计划与步骤]
    P --> H
    O --> Q[run 返回文本 / stream_run 产出 DONE]
    Q --> R[await host.close 停止工作并释放自有资源]
```

YAML 只描述行为配置。模型客户端、存储、命令执行器和交互通道都是 Python 对象，由宿主显式提供。`create_host` 选择官方基础组合；写插件的人才需要处理 `Kernel`、服务键和 `Scope`。普通使用者从 `axc_agent_engine.host` 导入。

`instantiate` 会先验证插件依赖，再按依赖顺序初始化。缺少插件、模型资源或必需服务立即失败。初始化失败会回滚；清理失败保留可重试资源，并同时报告原始错误，不能继续假装已装配成功。

## ReAct 与 POR 如何决定下一步

**ReAct** 按轮处理：请求模型，执行工具，将结果放回消息，再请求模型。没有工具调用的回复成为最终回答。达到轮次或时间限制会明确失败；不会把未完成的工具参数当成完整操作。

**POR** 先得到结构化计划，按依赖推进步骤，观察步骤结果，再决定继续、完成或调整剩余工作。已完成的有效步骤不会被一次重规划悄悄抹掉。计划替换先完整校验；校验失败保持原计划，不靠猜测修复模型输出。

共有 ReAct、POR、EO、CodeAct、PTC 五个可选循环插件。用户用 `runtime.strategy` 五选一，引擎装配对应服务；EO 侧重评估修正，CodeAct 侧重代码行动，PTC 侧重程序内工具编排。它们通过公开运行契约调用模型、工具和检查点，Kernel 不包含具体循环决策。详见 [五种循环模式](SDK.md#五种循环模式)。

## 钩子在什么时机运行

| 时机 | 插件钩子 | 作用 |
| --- | --- | --- |
| 开始运行 | `on_execution_start`、`inject_context` | 建立本次运行状态，补充插件上下文 |
| 请求模型前 | `transform_messages`、`pre_llm_call` | 压缩或检索消息、调整允许的请求内容；随后检查预算 |
| 模型返回后 | `post_llm_call` | 观察响应和用量；失败继续传播 |
| 工具执行前 | `pre_tool_call` | 允许、拒绝或明确修改参数；审批也是这一执行边界的一部分 |
| 工具返回后 | `post_tool_call`；失败时 `on_tool_call_failed` | 处理工具结果、审计和失败观察 |
| 一轮结束 | `on_round_end`、`should_stop` | 更新本轮统计，并在声明的边界决定是否停止 |
| POR 计划和步骤 | `on_plan_created`、`on_step_completed` | 观察计划与步骤，不绕过任务验收 |
| 正常完成 | `on_execution_complete` | 生成最终结果；返回文本可能与最后一个模型片段不同 |
| 运行离开 | `on_execution_end`；失败时 `on_error` | 收尾与故障观察，不把故障改成成功 |
| Agent 关闭 | 插件 `close` 与作用域清理 | 先停在途运行，再按逆依赖顺序清理；失败可重试 |

钩子是插件开发接口，不需要普通宿主逐个手动调用。每个插件只拥有其声明的资源；注入的模型和外部数据库仍由宿主负责关闭。

## 事件怎样出现

`stream_run` 返回异步事件迭代器。`EventType` 是枚举，`event.type` 表明事件种类。顺序由实际动作决定；并行步骤和工具可以交错，不能要求所有运行都有同一张固定事件列表。

- 文本流通常是 `STREAM_START → STREAM_DELTA... → STREAM_END`；思考流是 `THINKING_START → THINKING_DELTA... → THINKING_END`，只在供应方实际提供时出现。
- 工具参数可能先出现 `TOOL_ARGS_PREVIEW`，随后才有 `TOOL_CALL` 和 `TOOL_RESULT`。预览不能证明工具已经执行。
- POR 提供 `PLAN_CREATED`、`STEP_START`、`STEP_COMPLETED` 等进度。并行步骤的完成顺序可以不同于计划顺序。
- 用量通过 `COST_UPDATE` 更新；读最终 `DONE` / `CANCELLED` 的 `metadata["usage"]` 获取该运行聚合值，不能把各层事件再次相加。
- 普通终态为 `DONE`、`ERROR` 或 `CANCELLED`。`run` 把成功终态转换为字符串；失败和取消抛出对应异常。流式调用方必须检查终态。
- 主动提前停止消费时关闭流，或使用 `contextlib.aclosing`；这样运行能回收在途模型和工具工作。HTTP 客户端断连也走同一资源释放边界。

实时订阅不是持久日志。任务状态变化另有 `get_task_events` 的持久序号游标；断线后按游标读取，不根据一次 UI 是否收到消息推断任务结果。

## 审批、取消和恢复

审批和提问必须通过当前运行的 `InteractionChannel` 回复。请求包含 ID，回复必须引用它；过期、重复或不匹配的回复明确失败。关闭运行会关闭其请求，不能让下一次运行误用旧回复。

`host.cancel_run(run_id, reason=...)` 请求停止普通运行。取消不能撤销已经写出的文件、支付或其他外部效果。恢复会核对检查点所有者、策略版本和未结算写入；存在未知效果时需要宿主核实，不能直接重放。

`resume_run` 继续同一个 run；`fork_run` 在允许的历史切点创建新的 run 和 Session；`rewind_session` 恢复某次运行前的会话历史。它们改变的是执行或会话状态，不是外部世界的事务回滚。完整返回、异常和清理流程见 [SDK](SDK.md)。

## 从对话走到交付任务

```mermaid
flowchart LR
    R[create 保存需求] --> S[submit_task 提交契约]
    S --> E[execute_task / run_workers]
    E --> W[一次尝试与工具效果记录]
    W --> C[submit_task_result 提交候选]
    C --> V[宿主独立验收器]
    V -->|满足规则| A[accepted]
    V -->|不满足| F[按策略失败或允许新尝试]
    W -->|外部写入未知| B[blocked]
    B --> Q[宿主核实并 reconcile_effects]
```

提交不是执行，执行结束也不是自动验收通过。验收器读取候选、需求版本和实际产物，并返回绑定内容哈希的 `VerificationRecord`。工作区可以隔离文件，命令是否影响外部系统必须由宿主执行器保证。详细流程见 [任务运行时](TASK_RUNTIME.md)；受控模型示例测试验证这些协议，不衡量真实模型推理质量。

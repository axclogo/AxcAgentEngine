# Python SDK 与宿主接入

[文档导航](README.md) · [首次运行](GETTING_STARTED.md) · [架构与资源归属](ARCHITECTURE.md)

本文说明宿主如何配置与使用已装配的 Agent。先完成首次运行，再按需要使用各节片段；`engine`、`agent`、`template` 及挂载资源均由宿主创建。插件如何实现见[插件开发指南](PLUGIN_DEVELOPMENT.md)。

## Agent YAML

```yaml
name: "data-analyst"
description: "Data analysis assistant"

runtime:
  strategy: por
  max_rounds: 500
  thinking: "auto"
  workspace: "/tmp/agent-workspace"
  allowed_capabilities:
    - "file_read"
    - "file_write"
    - "http_request"

system_prompt: |
  You are a data analysis assistant...

plugins:
  por: {enabled: true, mode: auto}
  builtin_tools:
    enabled: true
    load: ["get_time", "file_read", "file_write", "http_request", "artifact_read"]
    defer: ["file_write", "http_request"]

  knowledge:
    enabled: true
    sources: ["./docs"]
    namespace: "default"

  memory:
    enabled: true
    namespace: "default"
    scope_keys: ["tenant_id", "user_id", "agent_name"]
    sensitive_policy: "redact"

  compress:
    enabled: true
    summary:
      after_rounds: 8
    durable_tools:
      names: ["wait_task", "knowledge_search"]
      keep: 12

  risk_guard:
    enabled: true
```

要点：

- 插件注册由宿主代码通过 `PluginRegistry` 显式完成；Agent YAML 只启用和配置已注册插件。
- `builtin_tools` 未配置 `load` 时只加载 `get_time`，其他内置工具必须显式启用。
- 带非空 capability 的工具默认拒绝，必须写入 `runtime.allowed_capabilities`。
- 文件和命令类工具默认要求配置 `runtime.workspace`。
- LLM 配置由代码提供，不写在 Agent YAML。
- 官方内置插件的 YAML 只配置行为参数。外部 endpoint、API key、client 对象、索引、store、catalog 都必须在代码里通过 `mounts` 注入。

## Provider 配置

`AgentModels` 接收模型 provider 对象。`OpenAIClient(LLMConfig(...))` 是内置的 OpenAI 兼容 provider；自定义 provider 需要实现 `LLMProvider` 协议（`model`、`tool_name_mapping`、`chat`、`stream`、`ask`、`close`）。

```python
import os

from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.host import ConcurrencyConfig
from axc_agent_engine.bundles.default import create_agent_host
from axc_agent_engine.adapters.llm.config import LLMConfig
from axc_agent_engine.plugins.agent_runtime.registry import PluginRegistry
from axc_agent_engine.adapters.llm.client import OpenAIClient
from axc_agent_engine.bundles.builtin import BuiltinToolsPlugin, PORPlugin
from axc_agent_engine.extensions.tool_names import ToolNameMappingConfig

main_model_config = LLMConfig(
    base_url=os.environ["AXC_LLM_BASE_URL"],
    api_key=os.environ["AXC_LLM_API_KEY"],
    model=os.environ["AXC_LLM_MODEL"],
    timeout=120,
    max_concurrent_requests=32,
    requests_per_minute=0,
    rate_limit_queue_timeout=10,
    tool_name_mapping=ToolNameMappingConfig(),
)

registry = PluginRegistry()
registry.register_many([PORPlugin, BuiltinToolsPlugin])
engine = create_agent_host(
    plugin_registry=registry,
    concurrency=ConcurrencyConfig(
        max_engine_concurrent_runs=128,
        queue_timeout=30,
    ),
)
agent = engine.load_agent_template("./examples/01_basic_chat/agent.yaml").instantiate(
    models=AgentModels(default=OpenAIClient(main_model_config)),
)
```

工具名映射属于 provider 职责。内部工具名在 LLM 调用前编码为模型安全 function name，在 hooks/工具执行前解码回来。

## 运行时绑定

Agent YAML 描述稳定行为。运行时对象在模板实例化时由代码传入：

```python
agent = template.instantiate(
    models=AgentModels(
        default=gpt5_provider,
        utility=fast_provider,
        fallback=backup_provider,
    ),
    mounts={
        "knowledge.index": tenant_knowledge_index,
        "graph.store": tenant_graph_store,
        "skill.catalog": tenant_skill_catalog,
    },
    metadata={
        "tenant_id": "t_001",
    },
    overrides={
        "plugins.knowledge.namespace": "tenant:t_001",
        "plugins.skill.timeout": 30,
    },
)
```

- `models` 绑定这个 Agent 实例使用的模型 provider；宿主持有模型 provider。
- `mounts` 注入宿主持有的运行时资源；同名资源会覆盖 AgentHost 级资源。
- `metadata` 注入实例元数据；单次 chat/stream 请求的 metadata 仍可覆盖它。
- `overrides` 在插件初始化前 patch 并重新校验 Agent YAML 字段。它只接受 YAML 可序列化值，不能绑定运行时资源。

推荐使用的官方资源槽位是 `knowledge.index`、`graph.store`、`skill.catalog`、`tracing.exporter`。当前知识库插件也支持 `knowledge.documents`、`knowledge.embedding`、`knowledge.vector_store`、`knowledge.reranker` 等高级槽位，但它们仍然是运行时 mounts，不是 YAML 或 `overrides` 值。

## 请求 Metadata 与 Tracing

运行级 metadata 可以通过公开 Agent 入口传入，并进入 `ExecutionContext.state.metadata`。tracing 插件会把这些 metadata 安全复制到每个 span，同时保留 span 顶层的 `run_id`、`session_id`、`span_id`、`parent_span_id`。

```python
async for event in agent.stream_with_messages(
    messages,
    session_id="123",
    llm_options={"temperature": 0.2},
    run_options={"run_id": "run_abc"},
    metadata={
        "external_trace_id": "trace_1001",
        "conversation_id": 123,
        "agent_profile_id": 9,
    },
):
    ...
```

宿主应使用这个机制关联外部 trace 或审计记录。不要把外部关联 ID 塞进 prompt、tool args 或伪造 tool message。

## 取消与 Usage

每次单 Agent 运行都有独立的 `run_id`，可通过 AgentHost 停止。持久协作任务及其后代应使用 `engine.capabilities.require(TASKS).cancel(task_id, expected_version, reason)`，并核对副作用结算状态；运行取消不等于任务已完成或外部写入已回滚。

```python
engine.cancel_run("run_abc", reason="user_cancelled")
```

流式调用方会收到终态 `cancelled` 事件。非流式调用方会收到 `CancelledError`。终态 `done` 和 `cancelled` 事件都会在 `event.metadata["usage"]` 中携带聚合 usage：

```python
{
    "input_tokens": 1200,
    "output_tokens": 380,
    "total_tokens": 1580,
}
```

宿主应读取这个聚合值，不要从零散 LLM 事件或子 Agent 事件里自行累加。

## 多模态消息

上传、鉴权、OCR、图片识别、媒体 URL、base64 生成都属于宿主职责。引擎只接收标准化 message content parts，并通过 input/provider 边界传递：

```python
messages = [{
    "role": "user",
    "content": [
        {"type": "text", "text": "Explain this screenshot."},
        {"type": "image_url", "image_url": {"url": "https://example.com/screen.png"}},
        {"type": "image_base64", "media_type": "image/png", "data": "..."},
        {"type": "file_ref", "ref": "artifact:123", "metadata": {"name": "report.pdf"}},
    ],
}]
```

不支持的 part type 会直接失败。官方插件不访问宿主媒体服务，也不做部署相关的多模态预处理。

## ToolOutput 视图

`ToolOutput` 明确分离 LLM 上下文视图和 UI 展示视图：

- `content` 继续作为结构化工具结果，给宿主、UI、artifact 和程序化处理使用。
- `llm_view` 是可选的 LLM 文本视图。结构化 JSON 不利于模型理解时，工具应显式提供它。
- `context_view()` 写入 `MessageStore`，供下一轮 LLM 使用。存在受保护 `context_records` 时直接使用结构化 JSON；其他输出优先使用 `durable_summary`，其次 `llm_view`，最后使用完整 `content`，并保留通用附件引用。`summary` 是元数据，不替代 LLM 视图。
- `display_view()` 用于 `tool_result` 事件和宿主/UI 展示，暴露完整内容；UI 预览限制属于宿主 UI 层。
- 新代码应显式调用 `context_view()` 或 `display_view()`。

宿主不要 monkey patch `ToolOutput` 来改变 LLM 上下文行为。

工具实现禁止默认截断、省略或只给计数式 `llm_view`。列表类工具必须包含条目标识，例如名称、路径或 id。内容类工具默认返回完整内容，除非调用方显式请求 ranges 或分页。超大结果应外部化到 `ArtifactStore` artifact，`llm_view` 必须给出 `artifact_id` 并提示模型使用 `artifact_read` 或 `artifact_page`，不能输出含糊的省略文本。

工具可以提供完整的 `llm_view`，同时为宿主保留结构化 `content`。A2A 任务观测和产物引用通过结构化协议及受保护的 `context_records` 传递；压缩历史后仍须完整保留，不能依赖模型摘要。给人看的 `summary` 不具有任务验收权威。

## ArtifactStore

`ArtifactStore` 是大工具结果和工具产物的宿主存储边界。引擎定义协议，并提供 `InMemoryArtifactStore` 给本地开发和测试使用；生产宿主应通过 `create_agent_host(services=HostServices(execution=ExecutionServices(artifact_store=...)))` 注入自己的持久化实现。

协议支持以下操作：

- `put_text(...)` / `put_bytes(...)`：把文本或字节内容写入后端。
- `put_file_ref(path, ...)`：只注册文件路径引用，不把大文件读入内存，也不复制一份 10GB 文件。
- `read(...)` / `read_page(...)` / `search(...)`：分别由 `artifact_read`、`artifact_page`、`artifact_search` 暴露给模型继续读取。
- `stat(...)` / `delete(...)` / `delete_run(...)` / `gc(...)`：给宿主管理生命周期。

artifact 可携带 `run_id`、`expires_at`、`durable` 元数据。非 durable artifact 应按 run/session 策略清理；durable artifact 由宿主保留策略决定。

上述通用 `ArtifactStore` 与契约任务的不可变 `TaskArtifactStore` 不同；任务产物使用完整来源引用，没有自动 TTL 或 GC。

## 文件差异与上下文压缩

文件写入、追加和编辑提供 `FileChange` 回执；审批请求携带不写盘的预览差异，执行时校验原文件哈希。
compress 提供滚动摘要、`context_compacted` / `context_compaction_failed` 事件及宿主专用
`get_compaction_state` / `compact_session`。字段和明确失败条件见 [插件声明](PLUGIN_DECLARATIONS.md)。

## Sidecar 旁路能力

旁路能力在 `axc_agent_engine.sidecar`，由宿主显式调用，不属于 Agent 核心执行链路。详见 [axc_agent_engine/sidecar/README.md](../axc_agent_engine/sidecar/README.md)。

| 包 | 用途 |
| --- | --- |
| `sidecar.multi_agent` | 多 Agent 会话、调度器、停止条件、共享上下文 |
| `sidecar.simulation` | 结构化仿真内核 |
| `sidecar.eval` | 评测 case、标注 store、matcher、runner、report |
| `sidecar.agent_selector` | 宿主侧 Agent 路由和候选评分 |
| `sidecar.distiller` | 从轨迹蒸馏规则、工具偏好和 skill 候选 |
| `sidecar.failure_miner` | 聚类失败并建议修复/eval 覆盖 |
| `sidecar.cost_optimizer` | 成本估算和优化建议 |

sidecar 入口使用显式宿主上下文或逐轮契约：

- `EvalRunner.run_cases(..., context=EvalRunContext(run_options=..., metadata=..., case_run_options=..., case_metadata=...))`
- `MultiAgentSession(agents, runtime, contract_factory, SessionConfig(...))`，由宿主工厂为每轮创建显式契约
- `SimulationRunner.run/stream(..., context=SimulationRunContext(run_options=..., metadata=..., actor_run_options=..., actor_metadata=...))`

Eval/simulation 的 factory metadata 为各 case 或 actor 补充基础 metadata；MultiAgentSession 通过宿主工厂获得每轮契约。`EvalCase.metadata` 仍然是评测/评分元数据，不是 request metadata。

## CLI

```bash
export AXC_LLM_BASE_URL="https://api.openai.com/v1"
export AXC_LLM_API_KEY="sk-xxx"
export AXC_LLM_MODEL="gpt-4o"

axc chat --agent ./agents/my_agent.yaml
axc serve --agent ./agents/my_agent.yaml --port 8000
axc --log-level DEBUG --json-logs chat --agent ./agents/my_agent.yaml
```

CLI 日志参数是全局参数，需要放在子命令前。

以下命令按 CLI 的内置插件注册表装配 Agent，初始化配置的插件后输出 JSON，无需调用模型。

```bash
axc inspect --agent examples/01_basic_chat/agent.yaml
```

`strategy.reason` 中，`explicit` 表示模板点名选择，`single_enabled` 表示只启用了一个策略；未启用策略将直接报配置错误。输出包含插件初始化顺序、已注册工具及能力许可。运行时发现的工具在发现后才可见；自定义权限策略的静态许可显示为 `null`。宿主自行注册插件、挂载资源或注入权限策略时，可以直接调用已装配实例的 `agent.inspect()`。


## 运行中插话

启动时由宿主指定唯一的 `run_id`。宿主可以在模型或工具仍在工作时，通过同一 Agent 和会话发消息。重试时沿用同一个消息 ID 和正文。

```python
from axc_agent_engine.extensions.events import EventType

async for event in agent.stream("检查两份报告", session_id="review", run_options={"run_id": "review-42"}):
    if event.type == EventType.STEP_START and event.step_id == 1:
        receipt = await agent.send_message("review-42", "重点检查第二份",
                                           session_id="review", message_id="change-1")
    if event.type in {EventType.DONE, EventType.CANCELLED, EventType.ERROR}:
        print(event.metadata.get("processed_message_ids", []), event.metadata.get("unprocessed_message_ids", []))
```

`accepted` 表示消息已按顺序排队，`processed` 表示已进入本次运行的消息历史。已启动的工具可以先完成。POR 在运行中发出计划和步骤事件，下次规划时根据补充要求调整剩余步骤。宿主可调用 `engine.cancel_run(run_id)` 取消运行。离线示例可以分别演练正常完成和取消。[可运行示例](../examples/09_live_input/run.py)

多个 worker 共用检查点存储时，宿主须在启动或读取快照前为每个运行指定唯一执行者，插话和取消也路由给它；接管前须确保旧执行者已失去写入和调用工具的能力。启用租户记忆隔离后，旧快照缺少作用域时，宿主需从可信记录补回原归属才能恢复。宿主提供持久化 `CheckpointStore` 后，进程重启可以恢复已接收的输入。遇到写工具结果未知，恢复会暂停，错误中给出供宿主核对的调用 ID。[插件与恢复规范](PLUGIN_DEVELOPMENT.md)

从宿主保留的 `cp.forkable` 检查点调用 `await agent.fork_run(run_id, checkpoint_id)`，用 `resume_stream` 独立继续子分支。[执行分叉说明](ARCHITECTURE.md#execution-forks)

### 投递回执

| 回执 | 含义与宿主处理 |
| --- | --- |
| `accepted` | 已进入本次运行的待处理队列；同 ID、同正文重试不会重复入队 |
| `processed` | 已写入用户历史；模型或工具可能仍在执行，不表示整项工作完成 |
| `full` | 当前已有 128 条待处理消息；之后使用原 ID 重试 |
| `unprocessed` | 已保存的运行仍有这条待处理输入；恢复中断运行后再投递给循环 |
| `closed` | 没有匹配的活动接收方或已保存回执；新要求需开启新运行 |

运行 ID、消息 ID 和正文都不能为空。同一消息 ID 换正文会在回执仍可查询时直接报错。匿名运行使用空会话 ID；普通新运行使用新 run ID，恢复则沿用原 ID。

终态中的 `processed_message_ids` 和 `unprocessed_message_ids` 保持投递顺序。没有检查点存储时，回执只在运行留在内存期间有效；内存存储只延长本进程内的可查询时间，跨进程恢复需要宿主的持久化实现。

取消会立即关闭新消息入口；清理期间重试已知消息 ID 仍可取得回执。最终答复与新插话有先后顺序：先收到插话则继续同一历史，先完成则在完成 hook 前关闭入口。已派发的工具可以先结束。

启动或恢复会先保留运行 ID，再等待会话执行位和读取检查点。同一宿主内重复启动或恢复会报错；等待期间快照已被替换，也需要发起新的恢复请求。跨进程唯一执行者由宿主协调。

## 恢复与外部写入

`run_options` 支持 `run_id`、布尔值 `stream`、正整数 `stream_idle_timeout` 和人工交互通道 `interaction_channel`。轮次预算在 `runtime.max_rounds` 设置；恢复使用已保存的轮次与用量，不把预算重新置零。

`await agent.resume(run_id, message=text)` 把补充输入排在已保存的待处理消息之后。收件箱已满时，先不附加新文本恢复。已完成且没有待处理输入的运行直接返回已保存答复；附加新输入则从保存的历史开始下一轮。

启用检查点后，写工具在调用前保存调用 ID，再随执行进度记录结果。进程中断后仍未知的写入会阻止直接恢复，错误给出待核对调用 ID；宿主核对外部系统后处理。工具可用 `context["tool_call_id"]` 作为外部幂等键。取消不撤销已经发生的副作用。

自定义循环如何保存状态、消费恢复输入见[插件开发指南](PLUGIN_DEVELOPMENT.md)。具体快照与分叉限制见[恢复架构](ARCHITECTURE.md#resume-and-cleanup)；契约任务的中断尝试必须走[任务核对](TASK_RUNTIME.md#模型核对未知写入)，不能套用普通 Agent 恢复。

## 会话重置与持久化归属

`await agent.reset_session(session_id)` 删除指定会话历史并调用插件的 `on_session_reset`；空 ID 表示这个 Agent 的所有命名会话。存在活动或排队中的会话执行时拒绝重置，先结束或取消并等待运行终态。跨进程共享存储时由宿主协调重置。

重置涵盖会话历史和插件拥有的会话状态。长期记忆、外部召回索引、检查点与产物有各自的保留策略；要求彻底删除数据时，宿主还需清理这些资源。压缩边界存储应支持删除单会话和清空 Agent 范围，存储失败直接报告并保留重试机会。

记忆的身份范围与恢复要求见[记忆插件](../axc_agent_engine/plugins/memory/README.zh-CN.md)，会话操作工具、完成通知及回退见[会话指南](SESSIONS.md)。

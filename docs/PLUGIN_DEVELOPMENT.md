# Plugin Development

插件是可选行为的扩展边界。插件可以注入上下文、转换消息、观察 LLM 调用、定义工具、执行策略或后处理最终结果。
Plugins are the extension boundary for optional behavior. A plugin may inject context, transform messages, observe LLM calls, define tools, enforce policy, or post-process final results.

## Registration

插件注册必须由宿主代码显式完成。`Engine` 默认的 `plugin_registry` 为空，Agent YAML 只能启用已经注册过的插件。
Plugin registration must be explicit host code. The default `Engine` `plugin_registry` is empty, and Agent YAML can only enable plugins that were already registered.

```python
from axc_agent_engine import AgentModels, Engine, PluginRegistry
from axc_agent_engine.plugins.builtin import BuiltinToolsPlugin
from my_project.plugins import MyPlugin

registry = PluginRegistry()
registry.register(BuiltinToolsPlugin)
registry.register(MyPlugin)

engine = Engine(plugin_registry=registry)
template = engine.load_agent_template("./agents/my_agent.yaml")
agent = template.instantiate(models=AgentModels(default=llm))
```

YAML 只负责选择和配置插件，不负责 import 代码。
YAML only selects and configures plugins; it does not import code.

```yaml
plugins:
  my_plugin:
    enabled: true
    api_url: "http://localhost:5000"
```

## Lifecycle

宿主先校验所有已配置插件的 schema 和启用插件的依赖图。依赖先初始化，同批可运行插件按 phase、priority 排序。插件默认关闭，需要显式声明 `enabled: true`。构造函数只创建本地状态，资源在 `initialize` 中取得，`close` 应能处理部分初始化。

The loader validates configuration, missing dependencies, and cycles before the first initializer runs. A failure during initialization, strategy selection, or tool binding closes started plugins in reverse order, including the plugin whose initializer failed. Normal shutdown uses the same order. For immediate retries inside an event loop, use `await template.instantiate_async(models=...)` to wait for rollback. The synchronous entry point schedules rollback on the current loop when one is running. `await engine.close()` joins outstanding cleanup.

```text
initialize(config, plugin_ctx)
on_execution_start(exec_ctx)
inject_context(exec_ctx)
await transform_messages(messages, exec_ctx, current_message)
pre_llm_call(exec_ctx, messages, tools)
post_llm_call(exec_ctx, messages, response, duration_ms)
pre_tool_call(exec_ctx, tool_name, arguments)
post_tool_call(exec_ctx, tool_name, arguments, output, duration_ms)
on_tool_call_failed(exec_ctx, tool_name, arguments, error, duration_ms)
on_round_end(exec_ctx, user_message, assistant_message, tool_calls)
should_stop(exec_ctx)
on_execution_complete(exec_ctx, result, trace)
on_execution_end(exec_ctx, result, error)
close()
```

同步 hook 必须保持轻量，不能做阻塞 I/O。
Synchronous hooks must stay lightweight and must not perform blocking I/O.

工具 hook 可以返回 `(allowed, arguments)`，也可以从 `axc_agent_engine.plugins.base` 导入 `PreToolCallDecision`，随本次拒绝返回原因、错误码和详情。`allowed` 必须是布尔值。消息转换 hook 返回消息列表，停止 hook 返回布尔标志和原因。
Tool hooks return a boolean and an argument dictionary, or a `PreToolCallDecision` carrying the reason, code and details for that call. Message transforms return a list. Stop hooks return a boolean flag and a reason.

禁用的插件由加载器排除。预置插件的 hook 只处理已启用的运行实例。跟踪插件从本次工具调用读取 ID，审批响应的 `approved` 必须是布尔值。
The loader excludes disabled plugins. Tool tracing uses the ID assigned by the executor. Hosts must return a boolean `approved` in approval responses.

## Configuration Schema

可选字段省略时使用默认值。显式值按声明的类型校验，例如 `scope_keys: [tenant_id, user_id]`。逗号分隔字符串和显式 null 都不能充当数组。指定 `compress.boundary.resource` 时，宿主必须挂载符合 `CompressionBoundaryStore` 接口的资源。
Omitting an optional field selects its default. Explicit values must match the declared type. An explicit compression boundary resource must implement `CompressionBoundaryStore`.

插件必须声明 `config_schema`。未声明 schema 的插件不能注册，也不能通过 `AgentTemplate.instantiate()` 加载。
Plugins must declare `config_schema`. Plugins without a schema cannot be registered or loaded through `AgentTemplate.instantiate()`.

```python
from axc_agent_engine import BasePlugin
from axc_agent_engine.plugins.config_schema import PluginConfigField, config_schema

class MyPlugin(BasePlugin):
    name = "my_plugin"
    display_name = "我的插件"
    tool_declarations = ()
    capability_declarations = ()
    config_schema = config_schema(
        "my_plugin",
        "我的插件",
        "配置示例。",
        [
            PluginConfigField(
                key="api_url",
                label="接口地址",
                type="string",
                description="插件调用的后端接口地址。",
				label_en="API URL",
				default="http://localhost:5000",
			),
		],
        display_name_en="My plugin",
    )
```

schema 字段支持 `string`、`integer`、`number`、`boolean`、`object` 和 `array`，并可声明默认值、枚举、必填、嵌套对象、数组元素和 advanced 元数据。
Schema fields support `string`, `integer`, `number`, `boolean`, `object`, and `array`, plus defaults, enums, required flags, nested objects, array items, and advanced metadata.

宿主可以从注册表读取 schema，用于前端详情页、模板生成、默认值展示和可选校验。
Hosts can read schemas from the registry for detail pages, template generation, default displays, and optional validation.

```python
schemas = registry.list_plugin_config_schemas()
compress_schema = registry.get_plugin_config_schema("compress")
```

注册表会自动补充通用字段 `enabled`。启用的插件必须能注册、初始化并满足依赖，否则 Agent 加载直接失败；加载器会在初始化之前拒绝未声明的 YAML 字段。
The registry automatically adds the shared `enabled` field. Enabled plugins must be registered, initialize successfully, and have all dependencies loaded; otherwise Agent loading fails. The loader rejects undeclared YAML fields before initialization.

## Static declarations (3.4.0)

Third-party plugins must declare their complete tool surface and required
capabilities on the plugin class. Declarations must not depend on `__init__`,
`initialize`, host resources, or an Agent instance. Use empty tuples for plugins
with no tools/capabilities; inherited empty declarations only describe an empty
surface. Include tools hidden behind configuration or optional mounts.

第三方插件也必须提供类级工具与能力声明；无工具或无能力时填写空元组。声明不能依赖构造、
初始化、宿主资源或 Agent 实例。配置或资源开关控制的工具仍须全部列出。

```python
from axc_agent_engine import BasePlugin, ToolDefinition, ToolOutput
from axc_agent_engine.plugins import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.plugins.config_schema import config_schema

class MyToolsPlugin(BasePlugin):
    name = "my_tools"
    display_name = "我的工具"
    config_schema = config_schema(name, display_name, "工具配置。", [])
    tool_declarations = (
        ToolDeclaration("lookup", "查询资料", "lookup_read", "safe",
                        description="Look up reference material and return matching records."),
    )
    capability_declarations = (CapabilityDeclaration("lookup_read", "safe"),)
    depends_on = []
    dynamic_tools = False

    def get_tools(self):
        return [ToolDefinition(
            name="lookup", display_name="查询资料",
            description=self.tool_declarations[0].description,
            capability="lookup_read", risk_level="safe",
            is_read_only=True, execute=self.lookup,
        )]

    async def lookup(self, args, context):
        return ToolOutput.text("查询结果")
```

Tool declarations contain `name`, `display_name`, required keyword-only `description`, `capability`, `risk_level`, and `produces_file_changes`.
Use the English `description` for model tools and `display_name` for human-facing labels.
Plugins also declare host-only operations through `host_operations`; these are not model tools.
See [plugin declarations](PLUGIN_DECLARATIONS.md) for `FileChange`, approval previews and compaction APIs.
Capability declarations contain `name`, `risk_level`; the latter is one of
`safe`, `moderate`, `dangerous`. An empty tool capability means no capability gate,
so it needs no capability declaration. The registry rejects duplicate names,
invalid declaration risks/types, and static tools with undeclared capabilities.
Run consistency tests against default configuration and optional tool switches:
actual tools must be a subset with identical declaration metadata, including model description,
display name, capability, risk and file-change flag. Capability declarations must cover every non-empty actual capability.

工具风险和能力风险分别描述，不要求两者相同。例如 `memory_delete` 工具风险是 dangerous，
`memory_delete` 能力风险是 safe。声明只提供数据；宿主决定授权策略和界面提示，
不能把 safe 等同于引擎自动授权。现有工具风险和执行策略不因声明改变。

```python
from dataclasses import asdict
from axc_agent_engine.plugins.registry import PluginRegistry

registry = PluginRegistry()
registry.register(MyToolsPlugin)  # Does not construct the plugin. 不构造插件。
declaration = registry.get_plugin_declaration("my_tools")
payload = asdict(declaration)  # JSON-serializable metadata. 可序列化元数据。
prerequisites = registry.get_plugin_dependencies("my_tools")
# Factory functions must supply the class; the factory runs only in create/load.
registry_with_factory = PluginRegistry()
registry_with_factory.register_factory("my_tools", lambda: MyToolsPlugin(), plugin_cls=MyToolsPlugin)
```

The prerequisite list excludes the requested plugin, includes indirect dependencies
once, and uses the loader's topological sorting, phase and priority. Ties follow
breadth-first dependency discovery order (`depends_on` order). Only the requested
closure is checked. Unknown plugins, missing prerequisites, or cycles raise
`PluginInitError`; loading uses the same validation. The declaration's `depends_on`
contains direct dependencies only. Class metadata must remain stable after registration.

前置列表不含自身，包含去重后的间接依赖；按加载器的拓扑、阶段和优先级规则排序，同等级按
依赖发现顺序。查询不会启用或加载插件，不会授予能力。声明中的 `depends_on` 仍只含直接依赖。
插件元数据应在注册后保持不变。类注册和 Schema 查询均不实例化插件；工厂注册必须用
`plugin_cls=` 提供与实际返回对象一致的类级元数据。

For runtime-discovered tools, set `dynamic_tools = True`. MCP declares no fixed
tools or capabilities: tool names originate on remote servers, and capabilities
can be changed by `capability` / `tool_overrides` configuration. Its empty lists
are **not** a complete list or an indication that no permission is required.
Hosts must inspect discovered ToolDefinitions and configured capabilities before
applying their own policy. MCP tool labels use `MCP 工具：<remote tool name>`.

MCP 使用 `dynamic_tools=True`；静态空清单不代表没有工具或无需权限。宿主必须结合配置与
运行时发现结果处理动态能力。`dynamic_tools` 不允许省略已知的固定工具声明。

See [the 3.4.0 interface and builtin inventory](PLUGIN_DECLARATIONS.md) for all
public signatures, tool labels, capability risks, and dependency declarations.

## Tool Definitions

`ToolDefinition` 新增 `display_name: str = ""`，所有工具必须填写非空的面向用户的显示名（不限定语言）。
注册时空字符串、纯空白或非字符串直接抛 `ValueError`，包括运行时追加注册。
`@tool(name="lookup", display_name="查询资料")` 同样需要显式填写；显示名不进入模型工具 Schema。

工具必须返回 `ToolOutput`。非 `ToolOutput` 返回会被视为契约错误。
Tools must return `ToolOutput`. Non-`ToolOutput` returns are treated as contract errors.

Write settlement has two distinct boundaries:

- Ordinary Agent checkpoints: a returned `ToolOutput`, including an error, records a known tool return
  before post-tool hooks. The next applicable checkpoint clears that run's pending write marker.
- Contract tasks: a tracked write is `known` only when its returned output produces a successful `ToolResult` (`ToolOutput.is_error=False`).
  An error return marks `outcome_unknown`; exceptions, cancellation or missing results leave an unsettled intent.
  These prevent submission and require evidence-backed model reconciliation or host resolution. Even a known write followed by rejected business
  verification blocks automatic retry. An ordinary checkpoint does not settle the task's effect ledger.

普通运行的检查点记录“工具已返回”，不等于 A2A 任务确认“副作用已结算”。任务写操作返回错误仍需核对；
成功写入后业务验收拒绝也不能自动重试。不能把未知效果改成普通错误来绕过核对。

Reject invalid proposals before recording an effect. Collaboration preflight validates typed parameters,
registered verifiers and rules before writing an intent. Correctable validation errors return to the model;
permission, lease, storage and uncertain-effect failures still propagate. Do not catch all exceptions and
pretend a write was rejected before execution. Only kernel-owned result/disposition metadata tools opt out
of external-effect tracking; custom write tools must declare their effects truthfully.

每个工具应定义 `name`、`description`、JSON-schema-like `parameters`、`is_read_only`、`capability`、`risk_level` 和 `timeout`。
Every tool should define `name`, `description`, JSON-schema-like `parameters`, `is_read_only`, `capability`, `risk_level`, and `timeout`.

高风险工具必须使用非空 capability，让宿主可以显式允许或拒绝。
High-risk tools must use a non-empty capability so hosts can explicitly allow or deny them.

`ToolOutput.llm_view` 是给 LLM 理解工具结果的完整文本视图，不是 token 节省层。列表类工具必须输出完整条目标识，例如路径、名称或 id；内容类工具默认输出完整内容，片段读取必须由显式参数表达。工具实现禁止默认字符级截断、省略、只返回计数，或把 `summary` 当成唯一 LLM 内容。超大结果必须完整写入 `ArtifactStore` artifact，并在 `llm_view` 中给出 `artifact_id` 和后续读取方式。
`ToolOutput.llm_view` is the complete text view for LLM reasoning, not a token-saving layer. List tools must include full item identifiers such as paths, names, or ids; content tools return full content by default, and partial reads must be explicit parameters. Tool implementations must not default to character truncation, omission, count-only views, or `summary` as the only LLM content. Oversized results must be written in full to an `ArtifactStore` artifact, with the `artifact_id` and `artifact_read`/`artifact_page` follow-up path in `llm_view`.

每个官方工具的 `llm_view` 生成逻辑应有对应单测，避免结构化 `content` 已包含信息但 LLM 视图丢失关键信息。
Every official tool `llm_view` generator should have matching tests so structured `content` cannot contain information that the LLM view drops.

## Failure Policy

插件加载、依赖和 hook 异常都会直接抛出。不要在插件层吞掉配置错误或致命运行错误；需要可选能力时，应让宿主显式禁用插件或不配置对应能力。
Plugin load, dependency, and hook errors are propagated directly. Do not swallow configuration errors or fatal runtime errors in plugin infrastructure; hosts should explicitly disable optional plugins or omit optional capabilities.

## State

插件实例是 Agent 级作用域。单次运行状态应放在 `exec_ctx.get_plugin_state(plugin_name)`，或放在按 tenant/user/agent/session 分区的后端存储中。
Plugin instances are Agent-scoped. Per-run state should be stored in `exec_ctx.get_plugin_state(plugin_name)` or in a backing store keyed by tenant, user, agent, and session.

避免把“当前请求”状态保存在插件实例字段上。
Avoid keeping "current request" state on the plugin instance itself.

## Example

参考 `examples/05_custom_plugin`。
See `examples/05_custom_plugin`.

## Execution strategies

官方执行策略 `react` 与 `por` 随引擎分发。显式使用时，宿主注册插件类，Agent YAML 启用插件。
仅启用一个策略时自动选中；启用多个时通过 `runtime.strategy` 指定入口。POR 的子步骤复用 ReAct 实现，无需另启顶层 ReAct 插件。
路由完全由选中的策略插件决定；未启用策略直接报错。`runtime.routing` 已移除。

宿主从 `axc_agent_engine.plugins.builtin` 导入官方策略。模板实例化后可以用 `agent.inspect()["strategy"]` 查看实际选中的策略、选择原因和配置。

自定义策略继承 `ExecutionStrategyPlugin`，声明配置 schema，实现 `create_loop(runtime)`。
每次请求创建一个循环实例。其 `run(message, state)` 是异步生成器，必须产出终止事件。
恢复时引擎先核对策略名，再还原消息和用量，并把上次保存的策略状态传给新实例。

An execution strategy supplies the loop for one Agent run. Hosts register
the official strategies through the same registry used for hook plugins. Import the bundled drivers from
`axc_agent_engine.plugins.builtin`. The host selects a driver at agent binding time.
Use `agent.inspect()["strategy"]` to see the selected name, selection reason, and effective settings.

```python
from axc_agent_engine import Engine, PluginRegistry
from axc_agent_engine.plugins.builtin import PORPlugin, ReActPlugin

registry = PluginRegistry()
registry.register_many([ReActPlugin, PORPlugin])
engine = Engine(plugin_registry=registry)
```

```yaml
name: planner
runtime:
  strategy: por
plugins:
  react: {enabled: true}
  por: {enabled: true, mode: auto}
```

`react` runs the tool loop. `por` defaults to `por_first` and uses bounded
ReAct steps internally. Its `auto` mode starts with ReAct and hands a
structured plan to POR. Only one top-level loop runs. A single enabled
strategy is selected automatically. With several enabled, set
`runtime.strategy` to an enabled name. Templates without an enabled strategy fail.
`runtime.routing` has been removed; configure POR modes only under `plugins.por.mode`.

Subclass `ExecutionStrategyPlugin` from `axc_agent_engine.plugins.strategy`
and declare a name and config schema. Implement `create_loop(runtime)` to
return a fresh object for every request. Its `run(message, state)` async
generator yields engine events and finishes with DONE, ERROR, or CANCELLED.
The executor closes the generator at its first terminal event and owns the
execution hooks, usage accounting in DONE, and the final checkpoint.
`plugins.por.max_parallel_steps` 默认为 4，设为 1 可串行执行。每批只派发依赖已满足的步骤。各步骤共用本次运行的轮次预算。需要依次修改同一文件的步骤应声明 `depends_on`。已派发的步骤结束后，POR 会先处理待投递的指令，再派发下一批。

### StrategyRuntime

| Public operation | Behavior |
| --- | --- |
| `begin_round()` | Check cancellation, round count and elapsed time, then increment the round number. Call this once per round. |
| `check_cancelled()` | Check for cancellation between steps of a long-running round. |
| `history()`, `append_message(message)` | Read an independent history snapshot and append a message to the run. |
| `call_model(user_message, tools=None)` | Apply message transforms and model hooks. Forward each `Event`, then consume the final `ModelReply.message`. Use `async with aclosing(...)` when forwarding events. |
| `tool_schemas()`, `await execute_tools(calls)` | Obtain visible schemas and execute normalized calls through the host policy and audit sink. Each call supplies `id`, `name`, and an `arguments` dictionary. |
| `append_tool_results(results)`, `await end_round(user_message, reply, calls)` | Record tool messages and dispatch round-end hooks. |
| `await save_state(kind, state)` | Save a serializable dictionary of plugin progress alongside engine-owned messages, cursor and usage. |

每个请求独享一个循环实例。模型输出、工具权限与审计均经过上述接口。循环转发事件时应在 `finally` 或 `aclosing` 中释放自己持有的异步资源。调用方在收到首个终止事件时即可读取已写回的会话。

### Checkpoint migration

`state_version` is a positive integer on the plugin class, initially 1. Snapshots missing the strategy name or state version are rejected; no default version is inferred. A change of version invokes `migrate_state` with a detached copy before creating the loop, running execution hooks, or calling tools. The default implementation rejects other versions. A custom migration returns a dictionary or `None`. A successful resume writes subsequent checkpoints with the current version.

```python
# Methods on a strategy whose v1 payload used "position" for the next step.
state_version = 2

def migrate_state(self, state, from_version):
    if from_version == 1:
        return None if state is None else {"next_step": state["position"]}
    return super().migrate_state(state, from_version)
```

插件名标识检查点的归属，`state_version` 标识该插件保存的数据格式。迁移函数只转换自己的状态。宿主可用具有明确策略名和状态版本的快照验证显式迁移。缺少策略名或版本的快照直接拒绝，不推断归属或默认版本。

### Testing a host strategy

Import the following checks from `axc_agent_engine.plugins.testing` in your own async tests. Use a deterministic provider and expected replies.

```python
await assert_isolated_runs(agent, {"first": "first", "second": "second"})
await assert_stream_contract(agent.resume_stream(saved_run_id), content="restored")
await assert_cancellable_run(engine, agent, "block", ready)
await assert_stream_closes(agent.stream("partial"), released)
assert_tool_denied(await audit_sink.list_events(), "restricted-call")
```

The cancellation fixture sets an `asyncio.Event` called `ready` while blocked. The close fixture produces a nonterminal event and sets `released` in its cleanup. For the permission check, configure a tool with a capability outside the allowlist, invoke it through `execute_tools` and also assert its implementation was never entered. `assert_stream_contract` accepts `terminal=EventType.ERROR` or `EventType.CANCELLED` for other expected outcomes.

从仓库根目录运行离线示例验收 `python -m pytest -q tests/engine/test_example_strategies.py tests/engine/test_strategy_plugins.py tests/engine/test_strategy_state_versions.py`。用例覆盖同一 YAML 切换循环、并发隔离、取消、关闭、工具拒绝和跨进程恢复。`chat()` 和 `resume()` 在取消时抛出 `CancelledError`，流式入口产出 `CANCELLED`。

可运行的第三方循环见 [自定义循环示例](../examples/08_custom_loop)。在其 YAML 中切换 `runtime.strategy`，即可用同一宿主运行官方 POR 或自定义单轮策略。

The [custom loop example](../examples/08_custom_loop) registers both strategies and selects the active loop in YAML.

## Active input and durable execution

Call `await agent.send_message(run_id, text, message_id=key, session_id=session)` from the host. Use a fresh run ID for each new run and the original ID for resume. Use an empty session ID for anonymous runs. The host supplies authentication and routes requests to the engine instance that owns the active run.

| Receipt | Meaning and host action |
| --- | --- |
| `accepted` | Queued for this run. Retrying the same ID and text preserves its place. |
| `processed` | Already appended to user history. The model or a downstream tool may still be working. |
| `full` | 128 messages are pending. Retry the same ID later. |
| `unprocessed` | The saved run still contains this ID as pending. Resume an interrupted run to deliver it. |
| `closed` | No matching active recipient or recognized stored receipt. A new instruction requires a new run. |

IDs and text must be nonblank. Reusing an ID with different text raises `ValueError` when the receipt is available. Terminal events carry ordered `processed_message_ids` and `unprocessed_message_ids` when nonempty. Without a checkpoint store, receipts expire when the run leaves memory. Cancellation closes admission immediately. Retrying a known ID still reports its receipt during cleanup. Installing an in-memory store extends lookup within that process. Cross-process recovery requires a host store that atomically saves each checkpoint and returns the latest committed sequence.

Official ReAct and `StrategyRuntime.call_model()` admit queued input before assembling the next request. Custom loops deciding work without that helper can `await runtime.receive_messages()` to consume the pending text once. A final answer and a concurrent send have an order. If input wins, the engine continues the same history with a fresh loop state. If completion wins, admission closes before the completion hook. POR keeps completed steps and admits new instructions with the revised plan in one checkpoint. Steps already dispatched can finish.

Starting or resuming a run reserves its ID before waiting for a session slot or reading a checkpoint. A second attempt with the same ID raises `ValueError`. A persisted checkpoint replaced while the request waits for a slot also requires a fresh resume request. Competing engine processes still require coordination by the host.

宿主通过 `run_options` 指定本次运行的 `run_id`、布尔值 `stream`、正整数 `stream_idle_timeout` 和人工交互通道 `interaction_channel: InteractionChannel`。轮次上限在 Agent 的 `runtime.max_rounds` 配置中设置。恢复时沿用快照中的已用轮次；存储中的轮次和 token 计数必须是非负整数。
Hosts may pass `run_id`, `stream`, `stream_idle_timeout` and `interaction_channel` as per-run options. Configure the round budget through `runtime.max_rounds`. Resume uses the stored round and token counts, which must be nonnegative integers.

`resume(run_id, message=text)` queues one new instruction behind inputs already saved for that run. It receives an engine-generated message ID in the terminal receipts. A full inbox must first be resumed without extra text. The default loop receives the restored batch as its `message` argument with each instruction already present once in history. A strategy that consumes restored input at its own decision boundary can set `defer_resume_input = True`. With saved strategy state, the input then stays queued for that strategy's decision boundary. The bundled POR loop uses this mode to revise the remaining plan before dispatching its next step.

恢复时的补充输入排在原有待处理消息之后。第三方循环默认从 `message` 和历史中读取；同一运行 ID 被占用期间，重复启动或恢复会立即收到错误。

After a custom loop incorporates completed tool results, `save_state(kind, state)` marks that progress durable. Resume must continue from the supplied state without repeating work that it represents.

工具作者应准确声明 `is_read_only`。启用检查点后，引擎在调用写工具前保存调用 ID，随后在保存对应执行进度时记录已知结果。进程丢失且结果未确认时，恢复在调用工具前报错。宿主根据错误中的 ID 核对外部系统，决定后续处理。工具可以把 `context["tool_call_id"]` 用作外部服务的幂等键。取消不会撤回已经产生的外部副作用。插件状态版本与旧快照迁移规则见上文。

已完成的运行在没有待处理输入时，重复调用 `resume(run_id)` 直接返回已保存的答复，`resume_stream` 只发出一次携带用量的 DONE。提供补充输入会从已保存的历史开始新一轮循环。中断快照若只有工具请求、缺少对应结果，恢复会列出缺失的调用 ID。宿主按调用 ID 核对结果，补回缺失记录后可以重试。已有工具结果保持原顺序。POR 检查点内的非法步骤或未知状态会使恢复报错。

POR 在派发前检查已接收的插话。生成修订计划时又收到指令，会先处理新指令，再启动步骤。失败步骤的快照从重规划继续，已保存的重规划直接用于调度。已保存最终摘要时，恢复直接交付摘要。缺少已保存摘要时恢复报错，不从聊天记录猜测。

### Dependencies and migration

- Install `axc-agent-engine[mcp]` for standard MCP stdio, SSE or Streamable HTTP. Remove `use_sdk: false` and update simplified JSON-RPC servers to implement the MCP initialization handshake. The official Python SDK owns transport and protocol handling.
- Install `axc-agent-engine[workflow]` and pass `workflow_runtime_factory=lambda: create_workflow_runtime(prefer_burr=True)` to `Engine` to select Burr. Import the factory from `axc_agent_engine.workflow.factory`. Memory is the default in both installations.
- The knowledge plugin can load local documents or use a host-provided search resource. Remove the former `knowledge` extra from installation commands. Hosts using a separate FAISS index manage its dependency.
- Generic tool argument validation covers top-level required properties, property types, enums, numeric bounds and string length. Unknown properties pass through. Hosts that require recursive schemas, formats, combinators or additional-property enforcement must validate those constraints in their tools or a side-effect-free `validate_arguments` callback. A2A typed proposals, candidate output and verifier rules already use strict protocol/full JSON Schema validation; the generic subset does not relax them.
- Named compression boundaries belong to an agent and session. Anonymous calls have run-local compression state. External recall requires matching scope metadata. Existing unscoped recall entries need an owner before they can be reused.

### Resetting session state

`await agent.reset_session(session_id)` removes the named session’s messages and calls each plugin’s `on_session_reset(agent_name, session_id)` hook before returning. An empty ID covers all named sessions of that agent. The compression plugin deletes the matching boundary, including its summary, file cache and tool observations. A mounted compression boundary store supplies `delete(agent_name, session_id)` for one session and `clear(agent_name)` for an agent-wide reset. A store error propagates to the caller; cleanup should support retry.

A reset rejects a scope with active or queued session executions. Finish or cancel the affected run and await its terminal event before retrying. New named runs on that agent wait for the local reset to finish. Hosts sharing persistent stores between engine processes coordinate resets across those processes.

Session reset covers conversation history and plugin-owned session state. Host recall indexes and long-term memory have their own retention policies. They may still supply matching entries after a session ID is reused. Hosts requiring erasure must also remove those records and any retained checkpoints or artifacts.

### Memory scope and execution state

The memory plugin shares long-term records according to its configured `namespace` and `scope_keys`. Enable `session_scope` to include the session ID. Each scope loads its records before the first model request and owns its statistics and retrieval index. Keys using `%`, `|`, `=` or `:` inside an identity component now use an escaped representation in a separate KV prefix. Existing ordinary keys remain readable. For older records containing these separators, verify the original owner before copying records to the new scope. The original key alone can represent multiple identities. Parallel POR steps and restored runs inherit the memory scope resolved for their parent run. The memory plugin declares `requires_persisted_scope = True`; a checkpoint without `plugin_scopes.memory` is rejected before hooks or model calls, even if the caller supplies identity fields. A stored scope identifies the memory to restore; the host still authorizes the caller.

### Multi-process ownership

A host sharing a checkpoint store across workers must grant one live executor exclusive ownership of each run, before starting it or reading its checkpoint for resume. Keep ownership until the run stops and its final writes finish. Route live input and cancellation to that worker. Before handing off, stop or fence the previous worker so it cannot dispatch tools or write checkpoints. The engine's run claim is local to one Engine. Two workers can both pass the stale-checkpoint check. For external writes, use the recorded tool call ID for idempotency or reconciliation.

Repetition limits and reflection prompts belong to one execution context. Concurrent sessions, subsequent runs and isolated child steps get independent state. Within a run a reflection produced after a tool round is available to the next model request.

### Forkable checkpoints

A custom loop can call `await runtime.save_state(kind, state, forkable=True)` once all dispatched work has joined,
its results are in history and the state identifies the next action. The keyword accepts a boolean. Other intermediate saves remain recovery-only.
The engine marks a completed execution automatically. ReAct marks completed tool rounds. POR marks a saved plan,
a revision, the last merged result of a batch, and the saved summary. A partial parallel batch stays recovery-only.
An unresolved write blocks forking even if a strategy declares a cut.

插件实例仍为 Agent 级。无需继承状态的插件沿用默认实现。需要继承的会话私有数据由插件实现
`capture_session(ctx)`，同步返回可序列化字典；`restore_session(ctx, state)` 在子分支首次续跑前安装该副本。
安装须可重复执行，以允许存储失败后重试。插件写入 `plugin_scopes` 时，实现
`fork_scope(scope, source, target, state)` 核对来源归属并返回目标作用域。返回值为非空白字符串或 `None`。两个身份字典都包含宿主提供的可信字段。
恢复已有子分支时，来源和目标是同一身份。此时该方法校验并返回已保存的作用域，作用域变更会终止恢复。
使用无法按历史切点重建的会话私有外部资源时，插件应声明 `supports_session_fork = False`，此配置下不发布切点。

The memory plugin snapshots session-private records and rebinds them to the child. Shared memory stays in the
configured scope and can change independently of the checkpoint. Compression captures its historical summary,
file cache and tool context. Its external recall index has no historical export contract, so configuring that index
disables forks. Run-local approval queues, tracing and other per-execution resources start fresh.
See the [offline POR example](../examples/09_live_input/run.py).

## Contract-based collaboration

Plugins use `PluginContext.task_runtime` for engineering collaboration. Hosts inject TaskResources into Engine;
plugins must not construct a task database, artifact store or verifier registry. The old dispatcher context is removed.
Use the typed delegation tools for model-issued child tasks; they bind the current parent and enforce inherited inputs.
Calling the trusted host TaskService directly from an untrusted tool would bypass that authority boundary.
Task-bound runs receive the kernel `submit_task_result` and `replace_failed_task` tools through a per-run registry.
A custom strategy used for contract tasks must execute submissions and honor successful submission as a stop boundary;
a plain text reply is not a result. Ordinary conversation strategies retain their own final-text behavior.
See [Task runtime](TASK_RUNTIME.md) for contracts, immutable artifacts and acceptance.

人工交互请求和回复必须遵守 [InteractionChannel 协议](PLUGIN_DECLARATIONS.md#人工交互通道)：请求带 ID，回复单次接收，运行终止由引擎关闭通道。

### Compression recall resource contract

With `recall.enabled=false`, compression neither reads nor writes the recall resource. With recall enabled
and no resource name, it searches local conversation history. With a configured resource name, loading
requires that resource to implement both `search(query, top_k=...)` and `add_texts(texts, metadata)`.
Missing resources and incomplete interfaces are errors. Empty external search results remain empty;
compression does not switch to local recall. Provider exceptions propagate.

Both methods may return directly or return awaitables. Search returns a list of mappings with string `text`,
numeric `score`, and optional mapping `metadata`. Strings, `content` aliases, numeric strings and null results
are rejected. External entries must carry matching `metadata.scope` to enter model context.

### Context transformation and strict outputs

`BasePlugin.transform_messages` is an async hook. Implement it with `async def`; the engine awaits it on
its run event loop in ReAct, POR and custom strategies. There is no synchronous-hook compatibility path.
Recall resources are awaited on that same loop, without a worker thread or nested event loop. Cancellation
propagates through message transformation.

Compression rejects invalid roles and tool results without their call IDs. It preserves valid empty messages,
including empty tool results. ToolOutput's `context_view()`, `display_view()` and `durable_summary()` take no
truncation parameter; removed `max_chars` arguments are errors. The unused `durable_tools.max_chars` setting
is removed; protocol data retains its explicit budget checks.

Memory model extraction accepts only a JSON array of facts: string content, optional string type (default fact),
and optional numeric importance from 0 to 1 (default 0.5). No facts is `[]`. Markdown fences, surrounding prose,
pipe-separated records, malformed entries and score rescaling are rejected. Memory extraction and reflection
provider failures propagate; neither is treated as a successful empty result. MCP cleanup failures also
propagate, and failed connections remain available for an explicit subsequent cleanup attempt.

Injected policies, executors and stores retain their identity regardless of boolean value. Only `None`
means a resource is absent; the engine must not replace a false-valued host policy with a default policy.


辅助模型请使用 `await auxiliary_text(plugin_ctx.utility_model, prompt, purpose="plugin.operation")`，
从 `axc_agent_engine.llm.calls` 导入。供应方实现 `chat` 并返回 `LLMResponse`，包含实际 usage；
插件内部不调用丢失 usage 的 `ask` 捷径。后置模型 hook 可用 `response["kind"] == "auxiliary"`
识别辅助请求，不应递归发起辅助模型调用。

For auxiliary model work use `llm.calls.auxiliary_text` with the injected provider and a purpose.
During engine execution it applies cancellation/budget guards, attributes usage and reports post-call
telemetry. It does not transform an auxiliary prompt as if it were the main conversation.

宿主操作通过 `host_operations` 声明名称，需会话互斥的名称再放入 `exclusive_host_operations`。
引擎不判断具体操作名；互斥操作遇到活动或排队会话立即失败。关闭 Agent 会取消并等待正在执行的宿主操作。
Declare names in `host_operations`; list mutating operations in `exclusive_host_operations` to require
an idle session. Both use the same Agent lifecycle ownership as chat runs.

## Typed host and plugin interfaces · 2026-12-01

Host bindings remain explicit and separate from plugin configuration:

```python
from axc_agent_engine import Engine, EngineServices, EngineStorage
from axc_agent_engine.core.context import ExecutionPorts

engine = Engine(
    plugin_registry=registry,
    services=EngineServices(
        storage=EngineStorage(message_persistence=messages, kv_store=kv),
        execution=ExecutionPorts(artifact_store=artifacts, checkpoint_store=checkpoints),
    ),
)
```

`EngineServices.execution` supplies external execution ports; the engine creates its own run registry,
task runtime and event queue. `AgentTemplate.instantiate(models=..., mounts=...)` is unchanged.
Direct `Agent` construction uses `AgentDefinition`, `AgentModels`, and optional `AgentResources`.
引擎资源通过类型化宿主入口传入，YAML 仍只声明配置，插件不管理宿主基础设施。

- Use `PluginConfigField(key=..., label=..., type=..., description=..., ...)` directly;
  `config_field`, `object_field` and `array_field` have been removed. For object/array fields,
  declare `children`/`item_schema` and the intended `{}`/`[]` default explicitly.
- `@tool` keeps name, description and display name; execution policy is
  `options=ToolOptions(is_read_only=True, timeout=30, deferred=False)`.
- Artifact stores accept `lifetime=ArtifactLifetime(run_id=..., durable=..., expires_at=...)`.
  Custom store implementations must accept this contract for all three `put_*` methods.
- Auxiliary POR observations receive a `StepOutcome`; checkpoint persistence receives a `PlanCheckpointCursor`.
  Sub-agent completion events receive a `SubAgentOutcome`; these preserve the existing event payload.
- Tracing uses `SpanSpec`/`SpanOutcome`; memory uses `MemoryPolicy`, `MemoryAttributes` and
  `MemoryWriteAttributes`; graph audit uses `ToolAuditIdentity`/`ToolAuditOutcome`.
  These types belong to their plugin modules and must not be imported by the engine core.
- Sidecar evaluation accepts `EvalRunContext`; simulation accepts `SimulationRunContext`,
  `SimulationWorld` and `SimulationScheduling`; simulation sessions use `SimulationAgents`.
  Per-case/per-actor factories remain explicit and scoped to one run.

这些接口是一次明确迁移，旧的散装关键字参数会直接报错；没有兼容兜底或静默忽略。
`Engine` 的资源参数全部为 keyword-only；`MemoryService` 的资源和写入属性、
`SimulationRunner` 的可选依赖也必须显式命名，旧位置参数不能被误解释为新资源槽位。

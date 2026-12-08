# 宿主 SDK：输入、返回、异常和副作用

本指南对应 4.0.0 的公开契约；3.3.x 和本地开发版调用方先核对[升级指南](MIGRATION.md)。

[快速开始](GETTING_STARTED.md) · [工作方式](HOW_IT_WORKS.md) · [能力清单](API_COVERAGE.md) · [升级](MIGRATION.md)

引擎日常操作从 `axc_agent_engine.host` 导入；插件专属宿主能力从 `axc_agent_engine.plugins.<分类路径>.<插件目录>.host` 导入，sidecar 使用各应用包，完整清单见 [API 覆盖](API_COVERAGE.md#插件对宿主开放的能力)。`Host`、`Agent`、`AgentTemplate` 是使用者类型；底层 `Kernel`、服务键与插件运行协议见[插件开发](PLUGIN_DEVELOPMENT.md)。以下 `host`、`agent`、`template` 均指已经成功创建的对象。

## 读懂返回和异常

- 标注 `await` 的调用要等待完成；标注 `async for` 的结果是事件迭代器，创建迭代器不等于运行已完成。
- 本页主门面的 `get_*` 返回明确对象或抛异常；只有名字为 `find_*` 的试探查询允许返回 `None`。插件与独立 sidecar 的查询按各自 README 的明确返回约定使用。列表查询无结果时返回空列表。
- 修改操作成功返回具体结果或 `None`，不使用 `False` 表示操作失败。`can_rewind` / `closed` / `is_current` 是只读判断，因此返回布尔值。
- `AxcError` 是库定义业务异常的基类；不是 Python 数据转换和外部回调异常的统一包装。`InvalidArgumentError` 表示输入非法，`NotFoundError` 表示对象不存在，`StateConflictError` 表示状态或版本冲突，`HostActionRequiredError` 表示需要宿主处理。`MissingServiceError` 是服务缺失，信息会指出所需能力。
- `ConfigError` / `SchemaError` 是配置输入问题；`PluginInitError` 是插件装配失败；`ExecutionError`、`ExecutionCancelledError`、`ExecutionTimeoutError` 分别表示运行失败、取消、超时。
- `LLMError` 下的 `ProviderAuthError`、`ProviderBadRequestError`、`ProviderContractError` 分别说明认证、请求或供应方响应契约问题。允许重试的网络问题属于 `RetryableProviderError` / `LLMTimeoutError`。已输出部分流后不会悄悄重试拼接第二段回答。
- 宿主注入的模型、数据库、工具和插件可以抛自己的异常。策略明确处理的执行错误可能成为 `ERROR` 终态，其余异常和清理错误直接传播；多个清理失败可能组成 `ExceptionGroup`。不能假定捕获 `AxcError` 就覆盖了全部 Python 或外部服务错误。

每张表的异常列列出方法自身的失败边界；有 IO 的行还可能传播外部资源错误。失败不代表外部副作用已回滚。

<a id="host-contract"></a>

## 创建、配置和管理 Host

```python
from axc_agent_engine.host import AgentModels, HostServices, PluginRegistry, ReActPlugin, create_host

registry = PluginRegistry()
registry.register_plugin(ReActPlugin)
host = create_host(plugin_registry=registry, services=HostServices(checkpoint_store=checkpoint_store))
template = host.load_agent_template("agent.yaml")
agent = await template.instantiate(models=AgentModels(default=model))
answer = await agent.run("你好")
```

`model`、`checkpoint_store` 是宿主事先创建的资源。最短完整程序见[快速开始](GETTING_STARTED.md)。

| 方法 / 属性 | 返回 | 异常与条件 | 副作用 |
| --- | --- | --- | --- |
| `create_host(*, resources=None, concurrency=None, plugin_registry=None, runtime_plugins=(), services=None)` | `Host` | 配置或依赖不完整失败；同步装配部分失败抛 `RuntimeInitializationError`，带可回收资源 | 装配基础运行插件；不调用模型 |
| `host.validate_agent_config(config: dict[str, Any])` | `list[AgentConfigIssue]` | 配置错误返回 path/code/message；非法插件注册元数据仍抛错 | 只校验，不加载；无 IO |
| `host.is_run_active(run_id)` | `bool` | 非空字符串 ID，否则 `InvalidArgumentError`；未知或已释放返回 False | 只读，包括等待执行槽、执行及取消清理中的运行 |
| `host.load_agent_template(yaml_path: str \| Path)` | `AgentTemplate` | 路径为非空 str 或 pathlib.Path，否则 `InvalidArgumentError`；YAML/引用提示词文件缺失 `NotFoundError`；目录路径 `InvalidArgumentError`；非 UTF-8 `ConfigError`；YAML/字段非法 `SchemaError`；其他读取 IO 故障 `HostActionRequiredError`，保留路径与 cause | 读取配置；不执行模型，不创建 Agent |
| `await template.instantiate(*, models, mounts=None, metadata=None, overrides=None)` | `Agent` | 已关闭 Host/重名：`StateConflictError`；metadata 非 dict：`InvalidArgumentError`；非法覆盖：`SchemaError`；模型/插件配置：`ConfigError`；插件声明/初始化：`PluginInitError`；服务缺失可为 `MissingServiceError` 或基座依赖校验 `ValueError`；回滚失败与原错误组成 BaseExceptionGroup | 初始化插件、绑定会话和工具，登记 Agent；失败回滚 |
| `host.get_agent(name)` | `Agent` | 不存在：`NotFoundError`；非法标识：`InvalidArgumentError` | 无 |
| `host.find_agent(name)` | `Agent \| None` | 非法标识：`InvalidArgumentError` | 无；仅缺失返回 None |
| `host.list_agents()` | `list[Agent]` | 无额外查询失败分支 | 返回当前已加载实例列表 |
| `await host.delete_session(name, session_id)` | `None` | 任意标识非法：`InvalidArgumentError` | Agent 已加载时重置其公开会话；未加载时通过同一会话工厂删除持久历史，不实例化 Agent 或调用模型 |
| `host.cancel_run(run_id, *, reason)` | `RunCancellation` | ID/reason 非法：`InvalidArgumentError`；非活动运行：`NotFoundError` | 请求停止；结果含 run_id、reason、already_cancelled，不等待外部效果回滚 |
| `await host.unload_agent(name)` | `None` | 非法 name：`InvalidArgumentError`；不存在：`NotFoundError`；活动运行内部卸载自身 Agent：`StateConflictError`；清理异常传播并保留失败对象 | 关闭指定 Agent 并解除登记 |
| `await host.close()` | `None` | 活动运行/宿主操作内部关闭其所属 Host：`StateConflictError`；清理失败传播，多个失败可组成 BaseExceptionGroup；再次调用重试失败资源 | 停止运行和任务工作，关闭自有插件；不接管注入模型/外部数据库 |
| `host.tasks` | `TaskRuntime` | 未挂载 task_runtime：`MissingServiceError` | 无；任务方法见下表 |
| `host.events` | `asyncio.Queue[Event]` | `await get()` 在空队列时等待；`get_nowait()` 空队列抛 `asyncio.QueueEmpty` | 消费宿主级通知；不会重新执行运行 |

`validate_agent_config` 接收已解析的配置字典，返回不可变 `AgentConfigIssue(path, code, message)` 列表；空列表表示静态校验通过。`path` 是字符串/索引组成的 tuple。顶层和 runtime 使用同一 AgentConfig schema，插件使用注册表的配置 schema，并复用策略选择及依赖检查；每个插件配置阶段报告首个错误，各插件可同时报告。不会调用工厂、initialize、模型或读取 system_prompt_file；资源存在性、插件 initialize 中的业务检查与真实装配仍在 instantiate 时执行。不能据此声称外部资源已就绪。

`is_run_active` 查询当前 Host 的进程内占用，不查询历史检查点，也不证明运行健康或交付成功。调用取消后，在清理完成前仍可为 True；流迭代器尚未消费时不占用运行 ID。

插件注册表由应用创建并保留 `registry` 变量，通过 `create_host(plugin_registry=registry)` 交给 Host。修改注册表不热替换已加载 Agent 的插件；普通 Host 不提供插件注册表查询属性。

普通 `Host` 不暴露 Scope 或资源注册表；业务对象在 `create_host(resources={...})` 或 `await template.instantiate(models=..., mounts={...})` 时显式注入。插件作者通过 PluginContext 使用声明的服务与资源。

`HostServices` 的可注入字段是 `checkpoint_store`、`message_store`、`kv_store`、`span_store`、`artifact_store`、`audit_sink`、`message_bus`、`command_executor`、`policy_evaluator` 和 `input_provider`。`None` 表示未提供该可选资源；需要资源的功能在使用前明确校验。自定义内核与工作流工厂属于插件开发装配，不是 HostServices 字段。

`ConcurrencyConfig(max_concurrent_runs=None, queue_timeout=None)` 的 None 分别表示不限宿主并发和无限等候；提供时必须是正数。

`AgentModels(default=..., utility=None, fallback=None)` 绑定主模型、辅助模型和显式回退模型；未提供 utility 时使用 default，这是公开配置语义。模型、密钥、端点不写入 Agent YAML。`overrides` 只修改 YAML 可序列化行为配置，`mounts` 才注入运行期对象。

<a id="agent-contract"></a>

## 运行与事件

| 方法 | 返回 | 异常与条件 | 副作用 |
| --- | --- | --- | --- |
| `await agent.run(input, *, session_id=None, options=None)` | 最终 `str` | `ERROR` 终态转 `ProviderError`，`CANCELLED` 转 `ExecutionCancelledError`，无终态结束为 `RuntimeError`；输入/options/session_id 非法：`InvalidArgumentError`；已关闭/重复活动 run_id：`StateConflictError`；准入超时：`ExecutionTimeoutError`；其他执行/清理异常传播 | 请求模型、调用允许的工具、保存历史与检查点 |
| `agent.stream_run(input, *, session_id=None, options=None)` | `AsyncIterator[Event]` | 输入/options/session_id 非法：`InvalidArgumentError`；已关闭/重复活动 run_id：`StateConflictError`；准入超时：`ExecutionTimeoutError`；运行也可交付 `ERROR` / `CANCELLED` 事件，流不把这两个事件转成文本入口的异常；执行/清理异常仍可直接抛出 | 与 run 同一执行链，逐条交付事件 |
| `await agent.resume_run(run_id, input=None, *, options=None)` | 最终 `str` | 非法 run_id/input/options：`InvalidArgumentError`；无检查点资源：`MissingServiceError`；快照不存在：`NotFoundError`；关闭/归属/快照来源/策略/并发冲突：`StateConflictError`；未知写入：`HostActionRequiredError`；准入超时：`ExecutionTimeoutError`；终态转文本异常与 run 相同 | 沿用原 run 与预算；完成快照无新输入时直接返回已保存答复 |
| `agent.stream_resume_run(run_id, input=None, *, options=None)` | `AsyncIterator[Event]` | 恢复参数/资源/归属/未知写入及准入错误与 resume_run 相同；`ERROR` / `CANCELLED` 按事件交付，不转为 ProviderError / ExecutionCancelledError；执行与清理异常可直接传播 | 恢复过程按事件交付 |
| `await agent.send_message(run_id, text, *, message_id, session_id=None)` | `SendMessageStatus` | 空标识/正文或非法 session_id：`InvalidArgumentError`；运行不存在：`NotFoundError`；会话/所有者不符、队列满、关闭或同 ID 换正文：`StateConflictError` | 幂等排队或查询该消息的已有回执 |
| `agent.inspect()` | `AgentDescription` | 已装配对象可直接读取 | 无；不调用模型 |
| `agent.tools.list_tools()` | `tuple[ToolDescription, ...]` | 无 | 只读当前目录快照 |
| `agent.tools.get_tool(name)` / `find_tool(name)` | `ToolDescription` / `ToolDescription \| None` | 非法名称 `InvalidArgumentError`；严格 get 缺失 `NotFoundError` | 只读，不执行工具 |
| `agent.tools` | 只读 `ToolCatalog` | 属性读取无额外业务失败分支；缺工具的 NotFoundError 只在 get_tool 调用时发生 | 查看已绑定工具；不用于运行中注册、卸载或替换 |
| `await agent.close()` | `None` | 活动运行/宿主操作内部关闭自身 Agent：`StateConflictError`；清理错误传播且可重试 | 停止该 Agent 运行并清理自有插件；宿主模型不随之关闭 |

`input` 是字符串，或非空 `list[LLMMessage]`。消息对象包含 role、content 和必要工具关联字段。`session_id=None` 不自动创建会话 ID，不读取或保存命名历史，但仍可保存运行检查点；命名会话使用非空字符串。多个 Agent 即使使用同一 session_id，也不会共享消息历史。

`RunOptions` 明确分离运行控制与模型参数：

| 字段 | 默认 | 含义 / 非法条件 |
| --- | --- | --- |
| `run_id` | `None` | 未指定时生成新 ID；指定时必须非空，不能同时隐藏在 metadata 里 |
| `stream` | `None` | 沿用入口默认；指定布尔值控制模型是否流式，不改变 run 返回文本、stream_run 返回事件的区别 |
| `stream_idle_timeout` | `None` | 沿用 Agent 配置；指定时为正整数秒 |
| `interaction_channel` | `None` | 为本次运行提供新的人工交互通道；已使用通道不能跨运行复用 |
| `model_options` | 新的空字典 | temperature、max_tokens 等供应方支持参数；不是宿主资源槽位 |
| `metadata` | 新的空字典 | 宿主可信身份/审计归属；不通过提示词伪装身份 |

`SendMessageStatus.ACCEPTED` 表示已入队，`PROCESSED` 表示已进入运行历史，`UNPROCESSED` 表示持久快照仍待处理。它们不是任务验收结果。终态的 `processed_message_ids` / `unprocessed_message_ids` 保持顺序；读取 `metadata["usage"]` 得到该运行的最终用量。

```python
from axc_agent_engine.host import EventType, RunOptions

async for event in agent.stream_run("检查报告", session_id="review", options=RunOptions(run_id="review-1")):
    if event.type == EventType.ERROR:
        raise RuntimeError(event.content)
    if event.type == EventType.DONE:
        print(event.content, event.metadata["usage"])
```

提前停止消费时关闭迭代器，推荐 `contextlib.aclosing`。共享持久存储的多个进程必须由宿主保证单 run 的唯一执行者；本地锁不能代替跨进程授权。

流也可能直接抛出异常，不能要求每次失败都先产出 `ERROR`。总运行期限等策略错误可能通过 `ERROR` 终态报告，所以 `run` 不保证把每种超时都转换为 `ExecutionTimeoutError`；应按上表区分终态转换与直接抛出的错误。

<a id="session-contract"></a>

## 会话、分叉与压缩

| 方法 | 返回 | 异常与条件 | 副作用 |
| --- | --- | --- | --- |
| `await agent.get_session(session_id)` | `Session` | 非法 ID：`InvalidArgumentError`；不存在：`NotFoundError`；持久存储异常传播 | 读取会话，可能从持久存储加载 |
| `await agent.find_session(session_id)` | `Session \| None` | 非法 ID：`InvalidArgumentError`；只有不存在返回 None，持久存储异常传播 | 同上 |
| `await agent.reset_session(session_id)` | `None` | 非法 ID：`InvalidArgumentError`；会话不存在：`NotFoundError`；活动或排队会话：`RuntimeError`；插件重置/持久删除错误原样传播 | 删除该会话历史并调用插件重置钩子；不删除外部长期记忆与产物 |
| `await agent.clear_sessions()` | `None` | 任一受影响会话活动或排队：`RuntimeError`；插件重置/持久删除错误原样传播 | 清空本 Agent 会话历史和相应插件会话状态 |
| `await agent.can_rewind(session_id, *, before_run_id)` | `bool` | 参数非法：`InvalidArgumentError`；无检查点存储：`MissingServiceError`；不具备合法回退快照返回 False；宿主存储错误传播，不转 False | 只读判断，不执行回退 |
| `await agent.rewind_session(session_id, *, before_run_id)` | `RewindResult` | 非法 ID：`InvalidArgumentError`；无检查点资源：`MissingServiceError`；没有匹配归属的 start 快照：`NotFoundError`；缺 system_prompt 来源：`StateConflictError`；非法历史：`ValueError`；会话忙：`RuntimeError`；插件/持久写入错误传播 | 恢复该运行之前的会话历史并通知插件；不撤销文件等外部效果 |
| `await agent.fork_run(run_id, checkpoint_id, *, metadata=None)` | `ForkedRun` | 非法 ID/metadata：`InvalidArgumentError`；无检查点：`MissingServiceError`；切点缺失：`NotFoundError`；归属/来源/不可分叉或未知写入：`StateConflictError`；快照消息历史非法：`ValueError`（写入前拒绝）；保存/补偿错误保留 ForkFailure 证据 | 生成新 run/session，写入独立检查点与切点历史 |
| `await agent.discard_fork(branch_run_id, *, branch_session_id)` | `ForkCleanupResult` | 非法标识 `InvalidArgumentError`；缺少检查点 `MissingServiceError`；清理失败 `HostActionRequiredError` | 幂等清理该分支的快照和会话；不触碰源 run |
| `await agent.get_compaction_state(session_id)` | `CompactionState` | 非法 ID：`InvalidArgumentError`；未加载压缩：`MissingServiceError`；无已保存边界：`NotFoundError`；已关闭、边界存储禁用或提供者返回类型错误：`StateConflictError`；资源错误传播 | 业务只读；底层 KV 查询可刷新 LRU |
| `await agent.find_compaction_state(session_id)` | `CompactionState \| None` | 缺插件：`MissingServiceError`；非法 ID：`InvalidArgumentError`；已关闭、边界存储禁用或提供者返回类型错误：`StateConflictError`；无状态返回 None，资源错误传播 | 业务只读试探；底层 KV 查询可刷新 LRU |
| `await agent.compact_session(session_id)` | `CompactionState` | 非法 ID：`InvalidArgumentError`；关闭/摘要或边界禁用/无可压缩轮次：`StateConflictError`；缺插件：`MissingServiceError`；会话忙：`RuntimeError`；模型/存储错误传播 | 生成摘要并保存压缩边界，发送压缩事件 |

`AgentDescription` 包含 `name`、`strategy: StrategyDescription`、`plugins`、`allowed_capabilities`、`policy`、`tools: tuple[ToolDescription,...]`。`ToolDescription` 的 `capability_allowed=None` 仅表示自定义策略不能静态判定，并非授权；`plugin_name` 是实际注册该工具的插件 ID，宿主无需按工具名猜测归属。

分叉不是跨存储事务。若分支会话写入失败，库补偿删除新检查点；补偿也失败时，从异常的 `fork_failure_of(error)` 取得 `ForkFailure`，记录其 branch IDs，再调用 `discard_fork`。不要重试同一次分支创建来碰运气。快照、会话历史与长期记忆的所有权详见[架构](ARCHITECTURE.md)。

<a id="interaction-contract"></a>

## 人工交互

每次运行新建 `InteractionChannel()`，通过 `RunOptions(interaction_channel=channel)` 注入。宿主只负责消费并回复，绑定和关闭由运行生命周期完成。

| 方法 / 属性 | 返回 | 异常与条件 | 副作用 |
| --- | --- | --- | --- |
| `async for message in channel` | `InteractionMessage`，按 type 区分 approval_request / question / request_closed / run_closed | 多消费者或跨事件循环使用：`StateConflictError`；结束后迭代自然结束 | 消费出站请求 |
| `channel.reply_to_request(request_id, *, reply=ApprovalReply(...))` | `None` | 未绑定/跨循环：`StateConflictError`；回复字段/类型非法：`InvalidArgumentError`；不存在、重复、超时或已结束：`InteractionRequestClosedError` | 完成对应审批请求 |
| `channel.reply_to_request(request_id, *, reply=QuestionReply(...))` | `None` | 同上；问题必须给非空 answer | 完成对应提问请求 |
| `channel.closed` | `bool` | 无 | 只读；不允许据此猜测某个请求仍能回复 |

`ApprovalReply` 与 `QuestionReply(answer="...")` 是有类型的字典数据。审批回复必须给严格布尔 `approved`，并可用 `reason` 说明；开启人工交互自检时还必须给 `decision_source="human"` 或 `"strategy"`。`approval_request` 除工具名、参数、风险和文件改动外，还携带 `explanation` 与 `self_checked`；只有已自检且说明非空的重新发起才会发布给人。UI 按 `message["type"]` 分支，再用同一 `request_id` 回复。

```python
channel.reply_to_request(request_id, reply={"approved": True, "decision_source": "human"})
channel.reply_to_request(request_id, reply={"approved": False, "decision_source": "strategy",
                                            "self_check_required": True})
channel.reply_to_request(request_id, reply={"answer": "继续"})
```

`self_check_required=True` 只能由策略回复，表示当前请求先关闭并由 Agent 自检；通道随后发出 `request_closed(reason="self_check_required")`，不是人工批准或拒绝。自动放行使用 `decision_source="strategy"` 且不要求自检；人决定的回复只接受已自检请求。完整往返流程见[插件声明](PLUGIN_DECLARATIONS.md#人工交互自检)。审批等待期限由插件配置决定；通道到期抛 `InteractionTimeoutError`，`human_in_the_loop` 将其转换为明确的审批拒绝工具结果。审批不代替工具权限和文件版本校验。请求发起接口属于插件开发场景，普通宿主不手动绑定或关闭通道。

<a id="task-contract"></a>

## TaskRuntime 与 Requirements

标准流程是：创建需求版本 → 提交任务 → 显式执行或启动 workers → 读取最终记录与独立验收结果 → 处理副作用或释放工作区。`TaskRuntime` 由 Host 关闭，不暴露内部初始化、租约心跳或手动校验组合。

| 方法 | 返回 | 异常与条件 | 副作用 |
| --- | --- | --- | --- |
| `submit_task(contract, idempotency_key)` | `TaskRecord` | `InvalidTaskError`、`TaskNotFoundError`、`TaskConflictError`：契约/引用/版本/幂等冲突；声明工作区但未注入提供者：`MissingServiceError` | 校验并持久保存；同 key 同内容不重复提交 |
| `submit_tasks(submissions)` | `list[TaskRecord]` | 契约或依赖环：`InvalidTaskError`；引用缺失：`TaskNotFoundError`；版本/幂等冲突：`TaskConflictError`；缺工作区服务：`MissingServiceError`；整批不写入 | 原子提交任务图 |
| `execute_task(task_id)` | `TaskRecord` | 缺任务：`TaskNotFoundError`；关闭/状态冲突：`TaskConflictError`；缺资源：`MissingServiceError`；候选/权限错误：`TaskError`；执行失败：`TaskExecutionError`；宿主验收异常原样传播 | 调度一次尝试、实际工具执行、独立验收、持久记录 |
| `execute_tasks(task_ids)` | `list[TaskRecord]` | 与 execute_task 相同；任一失败传播，其他任务已产生的副作用仍保留 | 并发执行 |
| `wait_task(task_id, *, timeout_seconds=None)` | `TaskRecord` | 非法期限：`InvalidTaskError`；缺任务：`TaskNotFoundError`；0 < 有限期限 ≤ 86400 秒；仅自身等待期限到达抛 `TaskWaitTimeoutError`，自定义验收器/工具的 `TimeoutError` 原样传播 | 驱动可执行工作并等待；可返回失败/blocked 记录，不保证 accepted；None 无限等待，超时不撤销任务 |
| `get_task(task_id)` / `find_task(task_id)` | `TaskRecord` / `TaskRecord \| None` | get 缺失 `TaskNotFoundError`；find 仅缺失返回 None，存储故障不吞掉 | 只读 |
| `list_tasks(query: TaskQuery \| None = None)` | `TaskPage` | 非法 query：`InvalidTaskError`；关闭：`TaskConflictError`；存储故障传播 | 只读，过滤及游标规则见任务指南 |
| `get_task_events(task_id, *, after_sequence=0)` | `list[TaskEvent]` | 缺任务：`TaskNotFoundError`；游标非非负整数：`InvalidTaskError` | 只读持久事件，返回严格晚于游标的记录 |
| `check_requirements(task_id)` | `RequirementCheck` | 不存在：`TaskNotFoundError` | 只读任务和依赖所引用的版本及最新版；用 is_current 判断 |
| `cancel_task(task_id, *, expected_version: int \| None, reason)` | `TaskRecord` | 显式整数旧版本/不允许状态：`TaskConflictError`；非法输入：`InvalidTaskError`；缺任务：`TaskNotFoundError` | None 在事务内按当前状态请求停止，终态及已有取消原样返回；整数仍严格校验。持久请求后通知 worker，不等待清理；未知写入保持 blocked，清理错误由执行/worker/关闭等待方观察 |
| `reconcile_effects(task_id, *, expected_version, resolution)` | `TaskRecord` | 非 EffectResolution：`InvalidTaskError`；缺任务：`TaskNotFoundError`；状态/版本/尝试预算或过时需求冲突：`TaskConflictError`；子任务未核对：`TaskHostActionRequiredError` | 写入宿主核实后的效果处置，不凭空证明外部事实 |
| `recover_tasks()` | `list[TaskRecord]` | 存储/资源错误传播；根核对自身期限到达为 `ExecutionTimeoutError`，宿主回调的 TimeoutError 原样传播 | 回收过期租约、记录中断、按规则进行只读核对 |
| `run_workers(*, poll_interval_seconds=0.1)` | 持续运行，结束返回 `None` | 间隔不满足 0 < 秒数 ≤ 60（含非数值）：`InvalidTaskError`；关闭：`TaskConflictError`；已记录的 Agent 尝试失败不结束循环；调度、存储、验收、核对及退出清理故障原样传播 | 消费持久任务队列；由取消/Host 关闭停止 |
| `release_workspace(task_id, *, attempt_id)` | `WorkspaceRecord` | 缺任务/尝试：`TaskNotFoundError`；活跃/并发释放：`TaskConflictError`；未知效果：`TaskHostActionRequiredError`；缺提供者：`MissingServiceError`；清理异常传播 | 先持久预约 releasing，再删除工作树并标记 released；失败保留 releasing 供宿主核查，保留不可变产物 |
| `requirements.create(requirement)` | `RequirementRevision` | 非本 scope 或非首版：`InvalidTaskError`；已有同版本（即使内容相同）：`TaskConflictError` | 持久保存第 1 版 |
| `requirements.revise(requirement, *, expected_revision)` | `RequirementRevision` | 非法 scope/版本增量：`InvalidTaskError`；需求缺失：`TaskNotFoundError`；expected_revision 过时：`TaskConflictError` | 保存下一版，使受影响未终结任务失效；历史 accepted 结论保留 |
| `requirements.get_latest(requirement_id)` | `RequirementRevision` | 不存在：`TaskNotFoundError` | 只读最新版本 |
| `requirements.get_revision(requirement_id, *, revision)` | `RequirementRevision` | revision 非正整数：`InvalidTaskError`；指定版本不存在：`TaskNotFoundError` | 只读指定版本 |

取消 `execute_task` 的等待协程不会停止受保护的内部 worker。`cancel_task` 持久请求取消但不等待清理；`await host.close()` 停止并等待全部任务消费者，之后宿主才释放借用资源。界面或上层协程的 cancelled 不能代替持久 TaskRecord 状态；取消与完成竞争时以任务记录为准。

表中任务方法均需 `await`。关闭后 list_tasks、submit_task(s)、execute_task(s)、wait_task、cancel_task、recover_tasks、reconcile_effects、run_workers、release_workspace 抛 `TaskConflictError`，不重新打开服务。`EffectResolution` 仅有 `SAFE_TO_RETRY` 和 `STOP_WITH_KNOWN_EFFECTS`；必须先在外部系统核实再提交结论。`TaskError` 的 code 标明具体任务错误；分类继承通用输入、缺失、冲突、需宿主处理与超时异常，参见 [任务指南](TASK_RUNTIME.md)。

<a id="registry-model-contract"></a>

## 注册表、模型与验收器

| 调用 | 返回与异常 | 副作用 |
| --- | --- | --- |
| `PluginRegistry.register_plugin(cls)` / `register_plugins(classes)` | `None`；非法/重复/清单不一致 `PluginInitError` | 记录类元数据；register_plugins 按顺序注册，后项失败不撤销前项；不构造插件，不连接外部服务 |
| `register_factory(name, factory, *, plugin_cls=...)` | `None`；缺少静态类声明、非 callable、重名或清单/schema 不一致：`PluginInitError` | 注册延迟工厂 |
| `create_plugin(name)` | `BasePlugin`；非法 ID：`InvalidArgumentError`；缺失：`NotFoundError`；返回类型/清单不一致：`PluginInitError`；工厂自身错误原样传播 | 调用工厂；宿主普通装配用模板即可 |
| `get_factory(name)` / `find_factory(name)` | callable / callable或None；非法 ID：`InvalidArgumentError`；严格get缺失：`NotFoundError` | 只读 |
| `list_plugin_ids()` | `list[str]` | 只读排序列表 |
| `get_plugin_manifest(name)` | 不可变 `PluginManifest`；非法 ID：`InvalidArgumentError`；缺失：`NotFoundError` | 只读，不构造插件 |
| `get_plugin_config_schema(name)` / `list_plugin_config_schemas()` | `PluginConfigSchema` / 名称到 schema 映射；非法 ID：`InvalidArgumentError`；缺失：`NotFoundError`；非法 schema：`PluginInitError` | 只读，不构造插件 |
| `get_plugin_declaration(name)` / `get_plugin_dependencies(name)` | `PluginDeclaration` / `list[str]`；非法 ID：`InvalidArgumentError`；缺失：`NotFoundError`；依赖缺失/环：`PluginInitError` | 只读，完整前置依赖按加载顺序返回 |
| `OpenAIClient(LLMConfig(...))` | 模型客户端；配置字段明确，未知参数不接受 | 构造不发送模型请求 |
| `await model.chat(messages, tools=None, **options)` | `LLMResponse`；官方 HTTP 认证/请求/网络映射见下；缓冲响应非法 JSON 的 JSONDecodeError、结构解析错误可原样传播 | 发送模型请求并计费 |
| `model.stream(messages, tools=None, **options)` | `AsyncIterator[LLMStreamChunk]`；HTTP 映射同 chat；非法 SSE JSON/缺结束标记：ProviderContractError；错误生成终态：ProviderError；其他解析错误传播 | 网络流；调用方负责完整消费或关闭 |
| `await model.ask(prompt, **options)` | `str`；模型调用错误同 chat；官方客户端返回内容非文本：ProviderContractError | 便捷单提示词；运行中插件应走带用量归属的辅助模型服务 |
| `await model.close()` | `None`；关闭客户端错误传播 | 释放宿主拥有的连接 |
| `VerifierRegistry.register_verifier(id, verifier, *, description, rule_schema)` | `None`；空/重复 ID、空描述、非法 schema、非 callable：`InvalidTaskError` | 注册验收函数和模型可见规则 |
| `VerifierRegistry.get_verifier(id)` | `Verifier`；缺失 `TaskNotFoundError` | 只读查询 |
| `await verifier(VerificationInput(...))` | `VerificationRecord`；宿主验收错误原样传播 | 由宿主实现决定，通常独立读取产物/运行检查 |
| `result_hash(result)` / `canonical_json(value)` | `str` / `str`；非 JSON 值或非有限数字：`InvalidTaskError` | 纯计算，无 IO；同一候选内容得到同一规范结果 |

公开数据对象构造不启动模型或任务；具体字段校验和转换错误见下节，不承诺所有 dataclass 自动做运行期类型校验。`TaskContract` 等记录不可变；`model_dump` / `model_validate` 属于其数据模型操作，不是另一套任务操作接口。生产数据持久化、沙箱、业务验证器和身份认证由宿主实现，资源协议的具体调用见 [资源与能力覆盖](API_COVERAGE.md)。

<a id="model-config-contract"></a>

## 模型配置默认值

`LLMConfig(base_url, api_key, model)` 三项必填。`temperature=0.7`；`max_tokens=None` 不发送此限制；`timeout=120` 秒；`extra_params` 为独立空字典；`tool_name_mapping` 默认为启用的 `ToolNameMappingConfig`，显式 None 关闭映射。`max_concurrent_requests=None`、`requests_per_minute=None` 分别不限并发和 RPM；`rate_limit_queue_timeout=None` 无限等候。非空模型名、有限温度、正 timeout/token/限额是有效输入契约；非法值抛 `InvalidArgumentError`。供应方支持的 temperature 范围由其 API 决定。 LLMConfig 的并发/RPM字段由 CLI 装配用于选择限流包装；直接创建 OpenAIClient 不自动启用限流，Python SDK 宿主需要显式构造 RateLimitedProvider。

流消费者提前关闭时，引擎会等待生产任务退出；模型或工具在退出清理中抛出的异常继续传播，不转成成功结束，也不在已关闭的流中追加错误事件。

`RateLimitedProvider(inner, max_concurrent=None, requests_per_minute=None, queue_timeout=None)` 显式包裹宿主模型；非法正整数限额/有限正数期限抛 InvalidArgumentError，None 表示不限制。构造不调用模型、不建立连接；调用、关闭和异常映射见下节，Host 不替宿主关闭包装器。

## 会话重置与持久化归属

`reset_session` / `clear_sessions` 清除本 Agent 的历史，并通知插件清理对应会话状态。长期记忆、外部附件、任务证据和副作用日志各有自己的寿命，不能用重置聊天代替业务数据删除。消息持久化按内部 scope_id 和 session_id 分隔，不读取没有 scope 的旧数据。

公开存储、工作区和资源方法的完整返回/异常/副作用表见[资源契约](API_COVERAGE.md#资源接口的调用约定)。

<a id="data-contract"></a>

## 数据转换与调用边界

这些方法只处理调用方已有数据，不保存会话、不提交任务。Python 签名调用错误（例如缺少必填实参）仍为 `TypeError`；不能把所有错误都解释成业务失败。下面“无业务异常”指合法字段数据没有额外的库定义失败分支，宿主负载中的复制/序列化回调异常仍原样传播。

| 方法 | 返回 | 异常与条件 | 副作用 |
| --- | --- | --- | --- |
| `LLMMessage.to_dict()` | `dict[str, Any]` | 无业务异常；不是网络请求校验器 | 复制消息字段，不发请求 |
| `Session.to_dict()` | `dict` | 无业务异常 | 复制历史和 metadata |
| `Session.from_dict(data)` | `Session` | 缺 `session_id`：`KeyError`；要求传已知字段结构的 dict，不额外验证消息内容 | 创建对象；messages/metadata 缺省空集合 |
| `Session.add_message(role, content)` | `None` | 无业务异常；调用者遵守字段类型 | 追加当前对象的消息，不持久化 |
| `Session.clear()` | `None` | 无业务异常 | 仅清空当前 messages，保留 metadata |
| `ToolArtifactRef.to_dict()` | `dict[str, Any]` | 无业务异常 | 复制引用及 metadata |
| `ToolArtifactRef.from_dict(data)` | `ToolArtifactRef` | 缺 id/kind/size：`KeyError`；不校验文件存在 | 创建引用，不读文件 |
| `ToolCallResult.to_dict()` | `dict[str, Any]` | 合法结果无业务异常 | 复制参数、内容和产物引用，不保存记录 |
| `AuditEvent.to_dict()` | `dict[str, Any]` | 无业务异常 | 复制审计字段；不调用 AuditSink |
| `ArtifactSearchMatch.to_dict()` | `dict[str, Any]` | 无业务异常 | 转换命中记录，不搜索 |
| `PolicyDecision.to_error()` | `ErrorEnvelope` | 无业务异常；不表示授权已执行 | 构造错误数据，不抛出它 |
| `fork_failure_of(error)` | `ForkFailure \| None` | 无业务异常；无附带分支失败时 None | 查询异常附带证据，不清理分支 |
| `RuntimeInitializationError.close()` | await 后 `None` | 未完成资源清理异常原样传播；多个失败可为 ExceptionGroup | 重试该异常保留的部分装配资源清理 |
| `Event.tool_call/tool_args_preview/tool_result/error/done/cancelled/step_start/step_completed/delta/plan_created/state_change/cost_update/sub_agent_start/sub_agent_step/sub_agent_complete(...)` | `Event` | 无业务异常；遵守各工厂字段签名，嵌套负载复制异常原样传播 | 仅构造指定 type 的事件，不发布、不执行工具 |
| `task_runtime_plugin(resources)` | 插件描述对象 | 清单文件读取 OSError/UnicodeError 或校验 ManifestError 传播；create_host 挂载失败包装为 RuntimeInitializationError，original 保留装配错误 | 读取官方清单；此时不执行任务、不关闭宿主资源 |
| `TaskRunOptionsFactory(identity)` | `RunOptions` | 宿主函数的异常原样传播 | 每次任务执行/核对取得运行配置；不得据此绕过任务权限 |
| `InteractionChannel.request_interaction(kind, fields, timeout)`（插件侧） | await 后 `InteractionReply` | 未绑定/跨循环：`StateConflictError`；类型/字段/期限非法：`InvalidArgumentError`；超时：`InteractionTimeoutError`；已关闭：`InteractionRequestClosedError` | 发布一个请求并等待唯一回复；普通宿主只消费、回复 |

<a id="task-data-contract"></a>

### 任务记录数据方法

适用于门面所有基于任务记录的 DTO，包括 TaskContract、TaskRecord、RequirementRevision、ArtifactRef 等；逐类型、逐方法索引在[覆盖清单](API_COVERAGE.md#逐方法异常核对)。这些方法的输入是数据，不能代替 `host.tasks` 操作。

| 方法 | 返回 | 异常与条件 | 副作用 |
| --- | --- | --- | --- |
| `Record(**fields)` | 对应记录类型 | 缺字段、未知字段、类型/约束非法：`InvalidTaskError`，cause 为原校验错误 | 校验并构造不可变记录，无 IO |
| `Record.model_validate(value)` | 对应记录类型 | 字段/类型/约束非法：`InvalidTaskError` | 校验数据，无持久化 |
| `Record.model_validate_json(text)` | 对应记录类型 | 非法 JSON 或字段约束失败：`InvalidTaskError` | 解析和校验，无 IO |
| `record.model_copy(update=None, deep=False)` | 同记录类型 | update 不符合记录约束：`InvalidTaskError`；无 update 时只复制 | 返回副本，不修改原对象；update 提供时重新校验完整数据 |
| `record.model_dump(...)` | `dict[str, Any]` | 合法记录默认转换无业务异常；自定义序列化选项/回调错误沿用 Pydantic 异常 | 返回字段数据，不提交 |
| `record.model_dump_json(...)` | `str` | 合法 JSON 记录无业务异常；自定义序列化选项/回调失败沿用 Pydantic 异常 | JSON 序列化，不写存储 |

Pydantic 继承的 `model_construct`、`model_rebuild`、`model_json_schema`、`model_validate_strings`、旧式 `parse_*`/`dict`/`json` 及各 `validate_*` 回调属于模型开发辅助接口，不是日常宿主任务流程；不能用绕过校验构造作为任务输入保证。TypedDict 的 dict 方法、Enum/异常的 Python 继承方法和 dataclass 自动生成方法沿用 Python 契约，不作为引擎另行提供的方法。内置插件类只用于注册；其 initialize/hooks/create_loop/close 归[插件开发契约](PLUGIN_DEVELOPMENT.md)。

<a id="constructor-contract"></a>

### 配置和数据对象构造

下表构造均返回对应类型实例，不进行模型调用/任务提交。未列额外约束的 dataclass 只按签名保存字段（部分复制嵌套集合），不会自动验证全部 Python 类型。构造参数缺失/未知仍抛 `TypeError`；有运行期校验的条目如下。内存/文件/Git 适配器构造及其 IO 边界见[适配器构造](API_COVERAGE.md#适配器构造与资源归属)。

| 构造入口 | 异常与条件 | 副作用 |
| --- | --- | --- |
| `ModelCallContext(purpose)` | 非空白字符串，否则 `InvalidArgumentError` | 不可变调用用途，不发起模型请求 |
| `AgentConfigIssue(path, code, message)` | Python 参数约束，无额外业务检查 | 不可变配置诊断 |
| `HostServices(...)` | 无业务校验异常；只有列出的资源字段 | 保存宿主资源引用，不关闭或连接资源 |
| `ConcurrencyConfig(...)` | 并发非正整数、期限非有限正数：`InvalidArgumentError`；None 不限 | 保存准入配置 |
| `RunOptions(...)` | 非法 run_id/stream/正整数空闲期限/交互通道、非 dict 选项或 metadata 内 run_id：`InvalidArgumentError` | 保存一次运行的配置 |
| `ToolCallOptions(...)` | 非法 run_id、通道、非 human initiator 或非 dict metadata：`InvalidArgumentError` | 保存人工调用控制与可信 metadata 副本，不执行工具 |
| `ToolCallError(code, reason)` | 无额外业务校验；Python 参数约束适用 | 保存失败码与原因，不抛异常 |
| `ToolCallResult(...)` | 无额外业务校验；嵌套复制与产物转换错误原样传播 | 保存结果快照，不写存储 |
| `AgentModels(default, utility=None, fallback=None)` | default 为 None：`ConfigError` | 保存模型引用；后续装配校验模型协议 |
| `LLMConfig(...)` | 模型名、温度、token/并发/RPM/期限约束非法：`InvalidArgumentError` | 保存模型配置；不发送请求 |
| `LLMMessage(...)` | 非法 role：`InvalidArgumentError`；不逐一校验所有消息负载字段 | 复制 tool_calls |
| `Checkpoint(...)` | 空身份/kind、非非负整数 sequence、非 Enum status、非 dict state/metadata：`InvalidArgumentError` | 复制 state/metadata；不保存快照 |
| `TaskResources(...)` | scope/worker_id 非法、缺 store/artifacts/verifiers、非正整数 max_concurrent、非 callable run_options/agent_resolver：`InvalidTaskError` | 保存显式资源；不自动创建数据库/工作区 |
| `WorkspaceHandle(...)` | contains_effects 非 bool：`InvalidArgumentError` | 声明已交付资源的身份；不创建目录 |
| `CommandSpec(...)` | 互斥执行形式、空 argv/command/cwd、非法 timeout：`InvalidArgumentError` | 描述命令；不执行 |
| `ToolCatalog(_items)` | 无构造时业务异常；_items 为 ToolDescription 元组 | 保存只读目录快照；普通宿主通过 agent.tools 获取 |
| 其余 dataclass 数据对象 | 无额外业务校验；Python 参数错误和宿主负载复制错误原样传播 | 构造数据，不持久化、不获得资源所有权 |

“其余”包括 RunCancellation、AgentDescription、StrategyDescription、ToolDescription、LLMResponse、LLMStreamChunk、LLMUsage、ToolNameMappingConfig、Event、Session、RewindResult、CompactionState、CheckpointStoreStats、ForkedRun、ForkFailure、ForkCleanupResult、TaskRunIdentity、VerificationInput、ArtifactLifetime、ArtifactStats、ArtifactCollectionResult、ArtifactRead、ArtifactSearchMatch、ToolArtifactRef、PolicyRequest、PolicyDecision、AuditEvent、CommandResult、InputProviderResult。ArtifactLifetime 的期限选择及 durable 处理在 ArtifactStore 写入时应用，不在 DTO 构造时校验。

`name in registry` 返回 bool，无状态变更；它不是严格 get 查询。`TaskAgentResolver(agent_name)` 是返回 Agent 的异步回调；`Verifier(VerificationInput)` 与 `TaskRunOptionsFactory(TaskRunIdentity)` 是宿主实现的 callable 类型约定，不能直接实例化来得到默认实现。

<a id="property-contract"></a>

### 只读属性

| 属性 | 返回 | 异常与条件 | 副作用 |
| --- | --- | --- | --- |
| `Agent.registered_name` / `strategy_name` | `str` | 已装配对象无额外查询失败分支 | 无，返回注册名/策略名 |
| `AgentModels.utility_or_default` | `LLMProvider` | 无额外业务异常 | utility 为 None 时返回 default，不创建模型 |
| `LLMProvider.model` / `OpenAIClient.model` / `RateLimitedProvider.model` | `str` | 自定义模型属性错误原样传播；官方客户端返回配置名称 | 无模型请求 |
| `LLMProvider.tool_name_mapping` / 对应适配器同名属性 | `ToolNameMappingConfig \| None` | 自定义模型属性错误原样传播 | 无；None 关闭映射 |
| `RateLimitedProvider.inner` | `LLMProvider` | 无业务异常 | 返回原包装模型，不转移所有权 |
| `TaskRuntime.requirements` | `Requirements` | 已挂载任务服务无额外属性失败分支 | 无；持久操作须调用需求方法 |
| `RequirementVersion.is_current` / `RequirementCheck.is_current` | `bool` | 有效记录无业务异常 | 只比较该查询快照，不重新读取最新版本 |
| `TaskContract.digest` | `str` | 有效 JSON 记录无业务异常；规范化约束同 canonical_json | 纯内容哈希计算，不提交 |

Host.tasks、Agent.tools、InteractionChannel.closed 及 Checkpoint.forkable/fork_blocker 分别见宿主、工具、交互与检查点契约；只读不代表判断后状态不会改变。


### 官方模型适配器的异常映射

OpenAIClient 将 HTTP 401/403 转为 ProviderAuthError，400/404/422 转为 ProviderBadRequestError，429/5xx 转为 RetryableProviderError，其他 HTTP 错误转为 ProviderError；httpx 超时转为 LLMTimeoutError，其他 httpx 网络错误转为 RetryableProviderError。响应声明生成错误或不完整 finish_reason 时为 ProviderError。chat 的 JSONDecodeError 和未被显式映射的结构解析错误不统一包装；stream 另将非法 SSE JSON 与无完成标记结束转为 ProviderContractError。客户端本身不重试，Agent 的重试策略与直接调用客户端不是同一层。

OpenAIClient 在首次请求时创建 HTTP 客户端；close 只关闭当前连接，后续新请求会重新创建客户端。RateLimitedProvider 的 chat/stream/ask 增加排队期限（ExecutionTimeoutError）与并发/速率占用，其余返回和异常来自 inner；stream 占用持续到流结束或关闭，清理异常传播。它的 close 直接调用 inner.close，没有另加永久关闭标记。


<a id="tool-declaration-contract"></a>

## 插件与工具声明

插件身份、中英文名称、用途说明、版本和依赖只来自 `manifest.json`。`PluginRegistry.get_plugin_declaration(name, config=None)` 不构造插件或 Agent；传入已校验配置时，返回该配置对应的完整声明。`PluginDeclaration.category` 为 `strategy`、`resource` 或 `capability`，`required_resources` 与 `optional_resources` 是完整资源契约。

每个固定工具都有唯一的 `ToolDeclaration`：

- `name`、`display_name`、`display_name_en`、`description`：模型读取英文 `description`，界面使用中英文显示名。
- `capability`、`risk_level`、`produces_file_changes`：能力授权与风险分别判断。
- `parameters`：完整参数 JSON Schema，可随已校验配置生成。
- `invocation`：`agent` 必须指定 Agent；`standalone` 可由 `Host.call_tool` 直接调用。
- `availability`：`ConfigAvailability` 或 `ResourceAvailability`，不是自由文本；`None` 表示无额外条件。
- `loadable`：是否允许进入插件的 `load`/`defer` 名单；False 也包含自动注册的可用工具。
- `dynamic_tools=True` 表示运行时还会发现工具，例如 MCP；动态工具同样携带完整声明。

`Agent.tools.list_tools()` 返回当前实例实际注册工具的 `ToolDescription`，其中 `declaration` 是完整声明，`plugin_name` 是所属插件，`capability_allowed` 表示能力是否已授权，`deferred` 表示是否延迟展示。静态声明不授予权限，也不保证宿主资源已经提供。

| 入口 | 返回 | 异常与条件 | 副作用 |
| --- | --- | --- | --- |
| `PluginRegistry.get_plugin_declaration(name, config=None)` | `PluginDeclaration` | 非法 ID：`InvalidArgumentError`；未注册：`NotFoundError`；配置或声明非法：`ConfigError` / `PluginInitError` | 只读，不构造插件 |
| `ToolDeclaration(...)` | 不可变工具声明 | 缺必填字段：`TypeError`；空名称/说明、非法 Schema、风险、调用方式或条件：`PluginInitError` | 无 IO |
| `CapabilityDeclaration(...)` | 不可变能力声明 | 空名称或非法风险等级：`PluginInitError` | 无 IO |
| `PluginDeclaration(...)` | 不可变插件声明 | 非法/重复工具或能力、未声明能力、类别或资源元数据非法：`PluginInitError` | 无 IO |

插件注册时校验声明；初始化后实际注册的工具必须与声明一致。动态工具必须携带声明，否则注册失败。插件只能读取自己声明的宿主资源，未声明访问抛 `UndeclaredResourceError`。

<a id="manual-tool-call"></a>

## 人工手动调用工具

`Agent.call_tool` 与 `Host.call_tool` 不调用模型，也不进入推理循环；参数校验、能力策略、审批、工具钩子、超时、回执、审计和取消复用模型调用的同一执行管线。调用以 `initiator="human"` 登记，不触发人工交互自检。

```python
from axc_agent_engine.host import InteractionChannel, ToolCallOptions

channel = InteractionChannel()
result = await agent.call_tool(
    "file_read",
    {"path": "README.md"},
    options=ToolCallOptions(
        run_id="manual-read",
        interaction_channel=channel,
        metadata={"tenant_id": "local", "user_id": "local", "session_id": "manual-read"},
    ),
)
if not result.success:
    raise RuntimeError(f"{result.error.code}: {result.error.reason}")
```

`ToolCallOptions.metadata` 是宿主可信身份和审计归属，不能伪装工具权限；引擎保留其中的业务 metadata，但强制 `actor="human"`、`invocation_initiator="human"` 和本次 `run_id`。需要会话身份的 Agent 工具由宿主提供 `session_id`。每次调用使用新的 `InteractionChannel`，宿主按[人工交互契约](#interaction-contract)消费审批或提问并回复。

| 方法 | 返回 | 异常与条件 | 副作用 |
| --- | --- | --- | --- |
| `await agent.call_tool(name, arguments, *, options=None)` | `ToolCallResult` | 非法名称/参数/options：`InvalidArgumentError`；未知工具：`NotFoundError`；已关闭或重复 run_id：`StateConflictError`；工具业务失败通过结果 `success=False` 返回 | 注册一次可停止运行；不调用模型，不写命名会话历史 |
| `await host.call_tool(plugin, name, arguments, *, config, workspace, options=None)` | `ToolCallResult` | 非法输入：`InvalidArgumentError`；未知插件/工具：`NotFoundError`；`invocation="agent"`：`InvalidArgumentError`；配置错误：`ConfigError` | 仅调用 standalone 工具；按配置临时装配插件，结束后关闭自有资源 |
| `host.cancel_run(run_id, *, reason)` | `RunCancellation` | 非法 ID/reason：`InvalidArgumentError`；运行不存在或已结束：`NotFoundError` | 请求停止，不承诺回滚外部副作用；宿主须等待调用返回后确认结束 |

`Host.call_tool` 只初始化目标插件；注册表同时注册 `human_in_the_loop` 时，独立调用也装配默认审批插件。带能力的 standalone 工具仍由 `HostServices.policy_evaluator` 决定授权，未提供策略时默认不授予这些能力；无能力工具（如 `get_time`）可直接调用。独立调用创建的插件作用域和工具注册表归 Host 跟踪，关闭 Host 会取消并等待在途调用结束。

`ToolCallResult` 包含 `run_id`、`tool_call_id`、`tool_name`、`arguments`、`success`、`content`、`error`、`duration_ms` 和 `artifacts`。失败时 `error` 是 `ToolCallError(code, reason)`；`to_dict()` 返回可直接持久化的 JSON 数据。参数校验、授权和审批拒绝都有稳定错误码，工具抛出的未知异常仍按引擎错误策略传播。

调用登记后可通过 `host.is_run_active(run_id)` 观察执行及取消收尾，结束时返回 False。本地命令执行器在取消时回收进程组；自定义 `CommandExecutor` 必须履行同样的取消与子进程清理契约。手动调用不写模型会话历史；文件、记忆、任务等工具自身产生的数据仍按各插件协议持久化。

<a id="workspace-command-contract"></a>

## 工作区命令参考实现

`WorkspaceCommandExecutor` 从 `axc_agent_engine.host` 导入，可传入 `HostServices.command_executor`，也可直接运行。
它限制命令的 cwd；**不是文件系统隔离沙箱**，命令仍可能访问工作区之外的资源，不能据此声明 `contains_effects=True`。

| 入口 | 返回 | 异常与条件 | 副作用 |
| --- | --- | --- | --- |
| `WorkspaceCommandExecutor(workspace, *, inner=None, log_dir=".axc/logs")` | 命令执行器；inner=None 选本地子进程实现 | 空 workspace：`ValueError`；路径解析的原生错误传播 | 保存工作区真实路径和执行器，不创建目录、不启动命令；外部 inner 仍由宿主拥有 |
| `run(spec)` | `CommandResult`；命令非零退出也返回结果，本地超时返回 timed_out=True/exit_code=-1 | cwd 解析后越界：`ValueError`；目录/命令/日志 IO 错误及自定义 inner 错误原样传播；取消传播 `CancelledError` | 创建 cwd、执行命令、向 log_dir 写一份日志；相对 log_dir 基于 workspace，绝对路径由宿主指定。日志写失败时命令可能已经完成，取消不承诺撤销命令副作用 |

## 五种循环模式

用户只选择 `runtime.strategy`：`react`、`por`、`eo`、`codeact`、`ptc`。五个选项对应五个独立循环插件，内部服务由官方组合装配，不需要用户另外选择基础循环或增强插件。

| 模式 | 侧重点与适用场景 | 区别与说明 |
| --- | --- | --- |
| `react` | 灵活选择下一步；交互、探索、短工具任务 | [逐轮行动与观察](../axc_agent_engine/plugins/general/reasoning/react/README.zh-CN.md)，不强制先规划 |
| `por` | 任务拆解和依赖协调；复杂工程、多阶段交付 | [规划、执行、观察和重规划](../axc_agent_engine/plugins/general/reasoning/por/README.zh-CN.md) |
| `eo` | 候选质量；写作、报告、按明确标准修正交付 | [生成、评估和修正](../axc_agent_engine/plugins/general/reasoning/eo/README.zh-CN.md)，评估不通过不会作为成功完成 |
| `codeact` | 直接计算和代码行动；数据分析、文件处理、编程 | [执行 Python 并根据输出修正](../axc_agent_engine/plugins/general/reasoning/codeact/README.zh-CN.md)，可直接调用原生工具 |
| `ptc` | 程序化工具组合；批量查询、多工具流程、质检汇总 | [程序内调用工具并筛选结果](../axc_agent_engine/plugins/general/reasoning/ptc/README.zh-CN.md)，普通工具通过 SDK 调用 |

```yaml
name: analyst
runtime:
  strategy: ptc
  workspace: /absolute/workspace
  allowed_capabilities: [python_exec]
```

`create_host()` 未提供自定义注册表时，官方组合预注册这五个插件；选择字段启用对应插件，参数放在对应的 `plugins.<模式>` 节点，选中插件不必再写 `enabled: true`。显式写 `enabled: false` 与选择冲突时直接报错。不指定 strategy 时仍要求恰好一个显式启用的策略；不会猜测模式。宿主传入自定义注册表时必须显式注册所选插件，缺少插件直接失败。其他工具和业务插件仍由宿主按需注册和启用。

代码模式还需宿主提供执行资源，以下接已有 `template` 和 `models`：

```python
from axc_agent_engine.host import LocalPythonProgramExecutor

agent = await template.instantiate(
    models=models,
    mounts={"program.executor": LocalPythonProgramExecutor()},
)
```

该本地适配器不提供系统安全隔离。宿主可实现 `ProgramExecutor.run(request, dispatch)`，在自己的隔离环境执行 Python，通过 `dispatch` 调用注册工具，返回 `ProgramResult(stdout, stderr, exit_code)`。返回或抛错前必须结束所有程序和 dispatch 工作，取消不能遗留后台调用。引擎不关闭宿主持有的执行器。完整预算、工具 SDK、检查点和失败条件见各插件说明。

宿主可以从注册表读取五个插件的配置 schema；其 `description` 与清单说明包含工作方式、模式区别、侧重点和适用场景，适合直接展示到五选一界面。选择模式不会自动授予文件、网络或代码执行权限。

## 插话拒绝与模型调用上下文

`Agent.send_message` 的状态冲突使用 `MessageDeliveryError(StateConflictError)`，通过 `.code: MessageDeliveryCode` 判断：`CLOSED="closed"`、`FULL="full"`、`OWNERSHIP_MISMATCH="ownership_mismatch"`、`MESSAGE_ID_CONFLICT="message_id_conflict"`。同 ID 同正文仍返回原回执；找不到运行仍抛 NotFoundError。宿主无需解析异常文本。正文和取消原因允许多行、Unicode 和空格，只拒绝非字符串及纯空白，不做标识格式处理。

`LLMProvider.chat(messages, tools=None, *, context: ModelCallContext | None=None, **kwargs)` 和 `stream` 使用同一上下文参数。引擎主调用（含流式、重试及显式 fallback）传 `purpose="conversation"`；辅助调用原样传用途，如 `context.summarizer`、`context.tool_summary`、`memory.plugin`、`planning.observer`、`planning.replanner`、`eo.evaluate`。插件可提供自己的非空用途名称。宿主供应方可以据此选模型或记账；引擎不创建供应商客户端或接管凭据。上下文独立于 model_options，不能用 model_options 覆盖引擎用途。直接调用客户端而未传 context 时为 None；OpenAIClient 消费此本地参数、不写入 HTTP 请求体，RateLimitedProvider 原样转交。

`ApprovalRequest.risk_level` 必填，取 `safe / moderate / dangerous / blocked`。HumanInTheLoop 在工具实际调用时使用声明的 tool.risk_level 作为基线，通过已挂载 RISK_CLASSIFIER 按名称和实际参数分类；官方分类器只向更高风险提升，包含 shell 命令检查和参数规则。阈值决定是否产生请求；auto_approve 是显式免审批配置。风险不是能力授权，审批不能解除其他策略的禁止。外部交互请求发起方也必须提供有效等级，缺失/非法值在发布前抛 InvalidArgumentError；不会默认为 safe。

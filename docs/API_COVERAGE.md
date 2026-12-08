# 宿主能力覆盖与公开边界

本清单对应 4.0.0；相对已发布版本的破坏性调整见[迁移指南](MIGRATION.md)。

[SDK 方法契约](SDK.md) · [任务运行时](TASK_RUNTIME.md) · [插件开发](PLUGIN_DEVELOPMENT.md)

本清单按宿主实际要完成的事情组织。使用者从 `axc_agent_engine.host` 导入，插件作者才需要 `extensions`、`kernel` 等开发层。公开类型没有 Port 后缀；协议是实现方式，不是额外的一套调用步骤。

| 宿主需求 | 公开入口 | 结果与归属 |
| --- | --- | --- |
| 创建宿主、选择行为插件 | `create_host`、`PluginRegistry`、`BUILTIN_PLUGINS` | 返回 Host；创建即校验基础依赖 |
| 加载/查找/卸载 Agent | `load_agent_template`、异步 `instantiate`、`get_agent` / `find_agent` / `list_agents` / `unload_agent` | typed对象；不存在不返回含义不明的False |
| 对话、结构化消息、事件流 | `Agent.run` / `stream_run`、`LLMMessage`、`RunOptions`、`Event` / `EventType` | 文本或事件迭代器 |
| 恢复、分叉、会话回退 | `resume_run` / `stream_resume_run` / `fork_run` / `discard_fork` / `can_rewind` / `rewind_session` | 快照、分支和回退结果有类型，未知效果不得重放 |
| 在途输入和取消 | `send_message -> SendMessageStatus`、`Host.cancel_run -> RunCancellation` | 消息ID幂等、reason必填，取消不回滚外部写入 |
| 会话读取/重置/全部清空 | `get_session` / `find_session` / `reset_session` / `clear_sessions` | Session；不暗含清空长期记忆 |
| 审批和提问 | `InteractionChannel`、`ApprovalReply` / `QuestionReply`、`reply_to_request` | 请求ID配对；生命周期由运行持有；支持自检说明与决定来源 |
| 人工手动调用工具 | `Agent.call_tool`、`Host.call_tool`、`ToolCallOptions`、`ToolCallResult` | 不调用模型，复用工具执行管线；可登记、停止并持久化结果 |
| 插件分组与工具目录 | `PluginRegistry.get_plugin_declaration`、`Agent.tools.list_tools` | category、完整参数、调用方式、条件与授权状态 |
| 压缩和观察摘要状态 | `Agent.compact_session`、`get_compaction_state` / `find_compaction_state` | `CompactionState`；需启用compress插件 |
| 任务提交、执行、等待 | `host.tasks.submit_task(s)` / `execute_task(s)` / `wait_task` / `run_workers` | `TaskRecord`；DONE不等于accepted |
| 任务取消、核对、恢复 | `cancel_task`、`reconcile_effects`、`EffectResolution`、`recover_tasks` | cancel_task 的 expected_version=None 原子请求当前任务停止，整数仍严格校验；保留副作用证据 |
| 需求版本管理 | `requirements.create` / `revise` / `get_latest` / `get_revision` | 精确 `RequirementRevision` |
| 判断任务需求是否最新 | **公开 `check_requirements`** | `RequirementCheck` 含每项引用版/最新版与 `is_current`，无写入 |
| 自定义独立验收 | `VerifierRegistry`、`VerificationInput`、`VerificationRecord`、`result_hash` | 声明description/rule_schema，候选hash绑定结论 |
| 与引擎一致的JSON | **公开 `canonical_json`** | 规范JSON字符串，无IO；无需导入domain |
| 持久任务和事件恢复 | `TaskStore`、`SQLiteTaskStore`、`get_task` / `find_task` / `get_task_events` | 重启可读取，游标按序号 |
| 提供工作区、集成补丁、释放 | `WorkspaceProvider`、`WorkspaceHandle`、`WorkspaceSpec`、`GitWorktreeProvider`、`release_workspace` | 显式效果隔离声明；产物与工作树寿命分开 |
| 不可变任务产物 | `TaskArtifactStore`、`FileTaskArtifactStore`、`ArtifactRef` | 内容哈希与生产者来源绑定 |
| 检查点和消息持久化 | `CheckpointStore`、`MessagePersistence`、对应内存适配器、`HostServices` | scope+session隔离，宿主拥有外部资源 |
| 审计、消息总线、KV、检索存储 | `AuditSink`、`MessageBus`、`KVStore`、`SpanStore`、`VectorStore` | 显式注入，错误不静默降级 |
| HTTP调用 | `/v1/chat/completions`、`/v1/agents`、`/v1/capabilities` | 明确兼容子集，见[HTTP API](API.md) |
| 网页抓取 | `WebFetchPlugin` | 注册后由 Agent YAML 启用；只读 HTTP/HTTPS，支持文本/Markdown/HTML |
| 使用自定义模型 | `LLMProvider`、`LLMConfig`、`OpenAIClient`、`AgentModels` | 模型配置/连接归宿主，协议返回标准类型 |

## 不作为普通宿主接口公开的内容

| 内容 | 为什么不公开 / 应用替代入口 |
| --- | --- |
| `Kernel`、`Scope`、`ServiceKey`、`Plugin` | 通用插件基座的开发层；正常应用使用 create_host 与typed属性。写新运行时插件时直接读内核文档 |
| `Host.plugin_registry` | 普通 Host 不公开；应用保存创建时传入的 PluginRegistry，注册元数据不需要查询运行内核 |
| `Host.capabilities` / `Host.resources` | 仅插件装配的 HostRuntime 契约使用；普通 Host 无 Scope/资源注册表属性，应用通过 create_host(resources=...)、HostServices 和模板 mounts 注入 |
| `ExecutionContext` / `ExecutionServices`、run control、准入锁 | 属于每次执行内部状态；宿主使用 RunOptions、HostServices、cancel_run，不自行改调度器状态 |
| Agent 的 check_shutdown / stop_admission / 字符串host_operation | 内部生命周期与分派；使用具名操作和close |
| `task_runtime/domain`、TaskExecutor、内部校验/租约/心跳 | 不允许应用绕过原子提交、授权、效果日志与验收；使用host.tasks标准流程 |
| 内部 `validate_submission` / `validate_resources` | submit_task(s)在真正写入前统一校验，拆成先校验后写入会产生竞态 |
| 通用生命周期 `begin` / `_bind_run` / `_close_run` | 生命周期由Host/Agent管理；人工通道一run一个，宿主仅消费回复 |
| `BasePlugin`、钩子、工具装饰器、StrategyRuntime | 插件作者契约，不属于只加载插件的宿主；[插件开发](PLUGIN_DEVELOPMENT.md)说明公开开发入口 |
| Sidecar 调度/仿真/评测应用 | 属于独立宿主应用，不是引擎隐藏服务；使用其明确公开包和[应用指南](../axc_agent_engine/sidecar/README.md) |
| 生产鉴权、远程数据库、沙箱部署、业务正确性判断 | 项目不伪造这些能力；宿主实现公开资源/验收协议 |

## 资源接口的调用约定

资源操作表中除 `get_stats`、`count`、`evaluate` 以及数据转换外均为异步；`subscribe` 是异步迭代器。宿主自己实现的资源可以抛自己的 IO/业务异常，这些异常原样传播；表中异常描述官方适配器及公开契约。KV 值、消息体、metadata 和审计 details 是宿主定义的 `dict[str, Any]` 负载，不是无类型的操作结果。外部资源由宿主拥有。

<a id="storage-contract"></a>

### KV、消息、审计与检索

| 方法 | 返回 | 异常与条件 | 副作用 |
| --- | --- | --- | --- |
| `KVStore.get_value(key)` / `find_value(key)` | `dict[str, Any]` / 同类型或 None | 非法 key：`InvalidArgumentError`；get 缺失/过期：`NotFoundError` | 内存适配器刷新 LRU、移除过期项；返回原 dict 引用，修改它会改变缓存值 |
| `set_value(key, value)` | `None` | 非法 key：`InvalidArgumentError`；存储异常传播 | 保留传入 dict 引用、重计 TTL，满容量逐出最旧项；后续修改该 dict 会改变缓存值 |
| `delete_value(key)` | `None` | 非法 key：`InvalidArgumentError`；缺失/过期：`NotFoundError` | 删除指定项，过期项也从缓存移除 |
| `list_keys(prefix=None)` | `list[str]` | 非法/空 prefix：`InvalidArgumentError`；None 不限前缀 | 内存适配器清理过期项 |
| `MessagePersistence.save(scope_id, session_id, messages)` | `None` | 存储错误传播 | 保存本范围消息的列表浅副本；内存容量满时逐出最早保存的会话，不写其他 scope |
| `load(scope_id, session_id)` | `list[dict[str, Any]]` | 存储错误传播；不存在返回空列表 | 返回消息列表浅副本，不刷新保存顺序；不会读取无 scope 的旧数据 |
| `delete(scope_id, session_id)` / `clear(scope_id)` | `None` | 存储错误传播 | 幂等删除一个会话/整个范围；不删除长期记忆 |
| `SpanStore.save_span(span)` | `None` | 适配器错误传播 | 保存跨度记录；内存容量满时逐出最旧记录 |
| `query_by_trace(trace_id)` / `query_by_session(session_id, limit=50)` | `list[dict[str, Any]]` | 非正整数 limit：`InvalidArgumentError` | 只读，消息与 metadata 字段由宿主定义 |
| `AuditSink.record(event)` | `None` | 适配器错误传播 | 保存 `AuditEvent`；内存容量满时逐出最旧事件 |
| `InMemoryAuditSink.list_events(event_type=None)` | `list[AuditEvent]` | 空/非法类型标识：`InvalidArgumentError`；None 表示全部 | 只读；允许插件自定义事件类型字符串 |
| `InMemoryAuditSink.count()` | `int` | 无 | 只读当前数量 |
| `VectorStore.add(texts, embeddings, metadata)` | `list[str]` | 三组输入长度不等：`InvalidArgumentError`；数值类型由宿主遵守，不另行校验向量维度 | 写入并返回生成的 ID，容量满逐出旧项 |
| `search(embedding, top_k=5)` | `list[VectorSearchMatch]` | 非正整数 top_k：`InvalidArgumentError`；空向量、不同维度或零范数的相似度为 0；非数值运算错误原样传播 | 只读；仅返回正相似度命中，每项 id/text/score/metadata |
| `delete(ids)` | `None` | 适配器错误传播 | 幂等删除向量记录 |
| `MessageBus.publish(channel, message)` | `None` | 非法/空 channel：`InvalidArgumentError`；已关闭：`StateConflictError` | 投递给当前订阅者，不保证离线持久化 |
| `subscribe(channel)` | `AsyncIterator[dict[str, Any]]` | 非法/空 channel：`InvalidArgumentError`；关闭后新订阅：`StateConflictError`；空闲期限到达正常结束，不抛超时异常 | 建立订阅；退出时回收监听，close 使已有订阅正常结束 |
| `request(channel, message, timeout=30)` | `dict[str, Any]` 回复负载 | 非法 channel/期限：`InvalidArgumentError`；回复期限到达：`ExecutionTimeoutError`；关闭（含等待中关闭）：`StateConflictError` | 临时订阅响应通道、发布请求、回收订阅 |
| `InMemoryMessageBus.close()` | `None` | 无额外失败分支 | 关闭所有订阅并拒绝新操作；宿主负责调用 |

内存适配器容量必须为正整数：KV `max_size=10000`、消息 `max_sessions=1000`、跨度 `max_spans=50000`、向量 `max_entries=1000`、审计 `max_events=10000`。KV `ttl_seconds=None` 不过期；MessageBus `idle_timeout_seconds=None` 不因空闲终止。有期限时必须为有限正数秒。

<a id="checkpoint-contract"></a>

### 检查点

| 方法 | 返回 | 异常与条件 | 副作用 |
| --- | --- | --- | --- |
| `CheckpointStore.save_checkpoint(checkpoint)` | `None` | 传入已构造 Checkpoint；字段校验发生于构造时，保存不另校验唯一性/序号连续性；存储错误传播 | 保存脱离调用对象的快照副本，按序号排序并执行容量逐出 |
| `get_latest_checkpoint(run_id)` / `find_latest_checkpoint(run_id)` | `Checkpoint` / `Checkpoint \| None` | 严格 get 缺失 `NotFoundError`；非法 ID：`InvalidArgumentError` | 读取副本；内存实现刷新 LRU |
| `list_checkpoints(run_id)` | `list[Checkpoint]` | 非法 ID：`InvalidArgumentError`；不存在返回空列表 | 按 sequence 排序读取；内存实现刷新 LRU |
| `list_runs(*, status=None, kind=None)` | `list[str]` | 非 CheckpointStatus 的 status 或空 kind：`InvalidArgumentError` | 只按每个 run 的最新 sequence 快照筛选，None 不限；返回当前 LRU 顺序，不更新顺序 |
| `delete_run(run_id)` | `None` | 非法 ID：`InvalidArgumentError`；存储错误传播 | 幂等删除该运行快照 |
| `InMemoryCheckpointStore.get_stats()` | `CheckpointStoreStats` | 无 | 只读数量和容量 |
| `Checkpoint.to_dict()` | `CheckpointData` | 无 IO 失败 | 复制可序列化字段，status 为字符串 |
| `Checkpoint.from_dict(data)` | `Checkpoint` | 非法字段/状态：`InvalidArgumentError` | 从 JSON 数据恢复 Enum，无持久化 |

`Checkpoint(run_id, ..., status=CheckpointStatus.RUNNING)` 的 run_id 必填。`forkable -> bool` / `fork_blocker -> str | None` 仅说明快照切点能否分叉，不执行操作；有效 state 上没有业务异常，None 表示无阻塞说明。内存存储 `max_runs=1000`、`max_checkpoints_per_run=1000`，各自 None 表示无限；0 和负数非法。多个进程共享存储时，宿主负责 run 所有权，不靠本地锁防并发重放。

<a id="artifact-contract"></a>

### 工具附件 ArtifactStore

任务 `ArtifactRef` 与普通工具 `ToolArtifactRef` 是两套不同来源协议，不能互换。

| 方法 | 返回 | 异常与条件 | 副作用 |
| --- | --- | --- | --- |
| `write_text(content, metadata=None, *, kind="text", lifetime=None)` | `ToolArtifactRef` | content 非 str：`InvalidArgumentError`；容量不允许：`StateConflictError`；其他字段遵守 DTO 契约，不做通用字段校验 | 保存完整文本，必要时逐出旧非 durable 内容 |
| `write_bytes(content, metadata=None, *, kind="binary", lifetime=None)` | `ToolArtifactRef` | content 非 bytes：`InvalidArgumentError`；容量不允许：`StateConflictError`；其他字段同 write_text | 保存完整字节 |
| `register_file(path, metadata=None, *, kind="file", lifetime=None)` | `ToolArtifactRef` | 源文件缺失：`NotFoundError`；其他文件访问 OSError 原样传播；容量不允许：`StateConflictError` | 保存宿主文件引用，不复制文件、不转移所有权 |
| `read_artifact(id, offset=0, limit=4000)` | `ArtifactRead` | 非法 ID、offset 非非负整数或 limit 非正整数：`InvalidArgumentError`；缺失/过期/源文件消失：`NotFoundError`；其他文件 OSError 传播 | 按字节分页并以 UTF-8 解码（非法/截断字节用替换字符），返回 next_offset/eof/size；刷新访问顺序并清理命中过期项 |
| `read_artifact_page(id, page=1, page_size=4000)` | `ArtifactRead` | page/page_size 非正整数：`InvalidArgumentError`；读取错误同 read_artifact | 不修改内容；缓存访问/过期处理同 read_artifact，不静默修正分页参数 |
| `search_artifact(id, query, max_results=20)` | `list[ArtifactSearchMatch]` | 非法 ID、非正整数上限/空 query：`InvalidArgumentError`；缺失：`NotFoundError`；文件读取错误传播 | 读取命中行与偏移，不修改内容；刷新缓存访问顺序并清理命中过期项 |
| `get_artifact(id)` / `find_artifact(id)` | `ToolArtifactRef` / `ToolArtifactRef \| None` | 非法 ID：`InvalidArgumentError`；get 缺失/过期：`NotFoundError`；find 缺失/过期返回 None | 查询引用，刷新缓存访问顺序，清理命中过期项；不检查引用源文件是否仍存在 |
| `delete_artifact(id)` | `None` | 非法 ID：`InvalidArgumentError`；缺失/过期：`NotFoundError` | 删除引用及自有内容；不删除宿主原文件 |
| `delete_run_artifacts(run_id)` | `None` | 非法 run_id：`InvalidArgumentError` | 删除该运行的非 durable 附件 |
| `collect_garbage(now=None)` | `ArtifactCollectionResult` | 非有限 now：`InvalidArgumentError` | 清理已过期记录，返回 deleted 和新 stats；None 使用当前时间 |
| `get_stats()` | `ArtifactStats` | 无 | 只读 entries/inline_bytes/容量/默认 TTL |

`InMemoryArtifactStore(max_entries=500, max_bytes=52428800, default_ttl_seconds=3600)`。None 分别表示无限/不过期，0、负数、bool、nan/inf 非法。若 durable 内容与新项无法一起放入容量，抛 StateConflictError，现存未过期内容保留（写入检查前仍会清理过期项）。`ArtifactLifetime` 指定运行归属、durable 与 expires_at；分页读取不代表原始内容被截断。

<a id="task-resource-contract"></a>

### 任务、工作区及宿主执行资源

| 方法 | 返回 | 异常与条件 | 副作用 |
| --- | --- | --- | --- |
| `TaskStore.read(scope_id, operation)` | 回调的泛型 `T` | 内存回调错误原样传播，只读写入为 RuntimeError；SQLite 捕获 sqlite3.Error（含回调内同类错误）转 HostActionRequiredError，其他回调错误原样传播 | 一致性只读事务，不调用模型 |
| `TaskStore.transact(scope_id, operation)` | 回调的泛型 `T` | 回调失败回滚；SQLite 的 sqlite3.Error 转 HostActionRequiredError，其他回调错误原样传播；线程中已开始的事务不因调用方取消自动回滚 | 持久原子修改；回调是同步可信宿主实现 |
| `SQLiteTaskStore.initialize()` | `None` | 路径校验在构造时完成；初始化 sqlite3.Error（包括父目录不存在、无写权限）：`HostActionRequiredError`，保留路径和 cause，可修复后重试 | 在宿主已创建的父目录中创建数据库、表与 WAL，不创建父目录；使用前等待完成 |
| `TaskArtifactStore.put(ref, content)` | `None` | 哈希/大小/来源不符：`InvalidTaskError`；内存容量不足或文件 IO：`HostActionRequiredError` | 保存与精确 ArtifactRef 绑定的不可变字节；重复同引用校验已有内容；文件实现创建 scope 子目录并持久刷新文件/目录 |
| `TaskArtifactStore.read(ref)` | `bytes` | 不存在：`TaskNotFoundError`；完整性不符：`InvalidTaskError`；文件 IO：`HostActionRequiredError` | 只读并验证，不猜测引用 |
| `WorkspaceProvider.prepare(contract, lease)` | `WorkspaceHandle` | Git 实现：未声明 workspace 为 InvalidArgumentError；基线对象非 commit 为 InvalidTaskError；基线不存在或目录/Git 操作失败为 HostActionRequiredError；宿主 executor_factory 错误原样传播 | 为尝试创建独占工作树目录和 Git worktree 管理记录；不修改源 checkout 文件 |
| `integrate(handle, patches)` | `None` | Git 实现：来源/权限不符为 InvalidTaskError；目录缺失为 TaskNotFoundError；Git 补丁失败为 HostActionRequiredError | 按顺序检查并应用依赖补丁，不改源 checkout；后续补丁/边界校验失败不撤销已应用部分 |
| `snapshot(handle)` | `bytes` | Git 实现：越界为 InvalidTaskError；目录缺失为 TaskNotFoundError；Git 启动/退出及 handle 目录访问失败为 HostActionRequiredError；其他路径/文件名解码错误原样传播 | 导出已跟踪变更和未被 Git 忽略的新文件的二进制补丁；新文件登记 intent-to-add，Git 忽略文件不进入补丁 |
| `release(handle)` | `None` | Git 实现：来源不符为 InvalidTaskError；目录缺失为 TaskNotFoundError；锁定或 Git 清理失败为 HostActionRequiredError | 删除工作树及其 Git worktree 管理记录，不改源 checkout 文件；普通宿主使用 `host.tasks.release_workspace` 先核对状态 |
| `CommandExecutor.run(spec)` | `CommandResult` | 适配器错误原样传播；退出失败由结果 exit_code 表达 | 实际命令副作用，由宿主实现隔离和取消保证 |
| `InputProvider.process(messages, context)` | `InputProviderResult` | 宿主实现异常原样传播 | 按宿主定义规范化输入；不隐式授权工具 |
| `PolicyEvaluator.evaluate(request)` | `PolicyDecision` | 宿主实现异常原样传播 | 宿主授权判断，不执行工具 |

`CommandSpec` 使用 argv 或明确 use_shell+command 二选一。`command=None`、`cwd=None` 表示未提供；`timeout=60` 秒，None 不限时，非法期限或相互冲突的执行形式在构造时抛 `InvalidArgumentError`。`CommandResult.stdout_path/stderr_path=None` 表示没有对应输出文件。`contains_effects=True` 必须来自宿主真实执行隔离保证，Git cwd 本身不提供沙箱。

### 数据方法与插件注册对象

数据转换、任务记录构造/校验、事件工厂、回调和初始化失败清理的返回、异常与副作用统一见 [SDK 数据方法](SDK.md#数据转换与调用边界)。尤其 `Session.from_dict` 与 `ToolArtifactRef.from_dict` 缺必需字段会抛 KeyError，不承诺所有数据对象都使用任务记录的 InvalidTaskError。

<a id="adapter-constructor-contract"></a>

### 适配器构造与资源归属

构造成功返回对应适配器实例。内存对象构造只分配本地集合/锁，不读写外部资源；非法容量统一为 `InvalidArgumentError`。具体容量/TTL 见上表。无 `close` 的内存适配器不需要额外生命周期调用。

| 构造入口 | 异常与条件 | 副作用 |
| --- | --- | --- |
| `InMemoryTaskStore(clock=...)` | 宿主 clock 在事务执行时调用，其异常传播；构造无业务失败分支 | 创建空任务存储，无持久化 |
| `SQLiteTaskStore(path)` | 空路径、`:memory:` 或路径解析 OSError：`InvalidArgumentError` | 仅解析路径；必须再 await initialize |
| `InMemoryTaskArtifactStore(max_bytes=67108864)` | 非正整数容量：`InvalidArgumentError` | 创建空不可变产物缓存 |
| `FileTaskArtifactStore(root)` | 根路径非目录或解析 OSError：`InvalidArgumentError` | 使用宿主已建根目录，构造不创建目录；put 才创建 scope 子目录 |
| `GitWorktreeProvider(repository, worktree_root, executor_factory=None, *, contains_effects=False)` | 路径解析 OSError、worktree_root 在源目录内、非法 contains_effects 或声明隔离却无执行器工厂：`InvalidArgumentError` | 解析路径；prepare 才创建工作树；不拥有宿主命令执行器 |
| `PluginRegistry()` / `VerifierRegistry()` | 构造无业务失败分支 | 创建空注册表，不装配插件、不执行验收器 |
| `InteractionChannel()` | 构造无业务失败分支 | 创建未绑定通道；绑定由运行管理 |

Path.resolve 的其他平台异常原样传播；例如 Python 3.11/3.12 遇循环符号链接可抛 RuntimeError（3.13 的对应 OSError 被包装为 InvalidArgumentError），不能把路径解析的所有失败都当作 InvalidArgumentError。

Git prepare 取消/失败只回收本次独占创建且未交付的目录；清理失败保留原错误上下文。TaskRuntime 在持久 attach 成功前负责回收 handle，attach 已提交或后续集成失败的工作区保留记录，由 release_workspace 明确释放。文件产物与工具 register_file 引用不会随会话清空自动删除。SQLite 事务和文件产物 put 使用后台线程；调用方取消不承诺中止已开始的持久写入，宿主应读取持久结果核实。 SQLiteTaskStore 的 initialize/read/transact 在确认取消前等待线程结束，存储或回调错误仍按上述分类传播；该等待不改变已提交事务的结果。

新增公开方法必须同步补充 SDK 契约、能力映射、迁移记录和真实可执行示例。

## 逐方法异常核对

每行是一个实际可调用入口或只读属性，勾选表示已对照实现核对其返回、异常条件和副作用。链接指向主要契约表；具体适配器的同契约方法逐入口列出，差异在资源表中单独说明。构造用 `Type.__init__` 标记，实际调用为 `Type(...)`。这不是把门面导出类型数当作方法覆盖率。

范围以 `host.__all__`、`PUBLIC_INTERFACES` 和适配器/DTO 的公开方法为准。Pydantic 的五种常用数据方法和构造逐记录列出；其余模型开发辅助方法、TypedDict/dict/Enum/Python 异常继承方法不作为引擎操作，边界见 [SDK](SDK.md#task-data-contract)。插件生命周期入口归插件开发文档，不要求宿主手工调用。`tests/docs/test_method_contracts.py` 校验新方法不漏列、旧方法不残留及契约链接有效；勾选的语义仍需人工核对实现，测试不代替审读。

| 公开入口 | 返回、异常条件与副作用契约 | 异常说明已核对 |
| --- | --- | --- |
| `AcceptanceCheck.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `AcceptanceCheck.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `AcceptanceCheck.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `AcceptanceCheck.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `AcceptanceCheck.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `AcceptanceCheck.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `Agent.call_tool` | [SDK](SDK.md#manual-tool-call) | [x] |
| `Agent.can_rewind` | [SDK](SDK.md#session-contract) | [x] |
| `Agent.clear_sessions` | [SDK](SDK.md#session-contract) | [x] |
| `Agent.close` | [SDK](SDK.md#agent-contract) | [x] |
| `Agent.compact_session` | [SDK](SDK.md#session-contract) | [x] |
| `Agent.discard_fork` | [SDK](SDK.md#session-contract) | [x] |
| `Agent.find_compaction_state` | [SDK](SDK.md#session-contract) | [x] |
| `Agent.find_session` | [SDK](SDK.md#session-contract) | [x] |
| `Agent.fork_run` | [SDK](SDK.md#session-contract) | [x] |
| `Agent.get_compaction_state` | [SDK](SDK.md#session-contract) | [x] |
| `Agent.get_session` | [SDK](SDK.md#session-contract) | [x] |
| `Agent.inspect` | [SDK](SDK.md#agent-contract) | [x] |
| `Agent.registered_name` | [SDK](SDK.md#property-contract) | [x] |
| `Agent.reset_session` | [SDK](SDK.md#session-contract) | [x] |
| `Agent.resume_run` | [SDK](SDK.md#agent-contract) | [x] |
| `Agent.rewind_session` | [SDK](SDK.md#session-contract) | [x] |
| `Agent.run` | [SDK](SDK.md#agent-contract) | [x] |
| `Agent.send_message` | [SDK](SDK.md#agent-contract) | [x] |
| `Agent.strategy_name` | [SDK](SDK.md#property-contract) | [x] |
| `Agent.stream_resume_run` | [SDK](SDK.md#agent-contract) | [x] |
| `Agent.stream_run` | [SDK](SDK.md#agent-contract) | [x] |
| `Agent.tools` | [SDK](SDK.md#agent-contract) | [x] |
| `AgentDescription.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `AgentModels.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `AgentModels.utility_or_default` | [SDK](SDK.md#property-contract) | [x] |
| `AgentTemplate.instantiate` | [SDK](SDK.md#host-contract) | [x] |
| `ArtifactCollectionResult.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `ArtifactLifetime.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `ArtifactRead.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `ArtifactRef.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `ArtifactRef.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `ArtifactRef.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `ArtifactRef.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `ArtifactRef.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `ArtifactRef.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `ArtifactSearchMatch.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `ArtifactSearchMatch.to_dict` | [SDK](SDK.md#data-contract) | [x] |
| `ArtifactStats.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `ArtifactStore.collect_garbage` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `ArtifactStore.delete_artifact` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `ArtifactStore.delete_run_artifacts` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `ArtifactStore.find_artifact` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `ArtifactStore.get_artifact` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `ArtifactStore.get_stats` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `ArtifactStore.read_artifact` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `ArtifactStore.read_artifact_page` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `ArtifactStore.register_file` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `ArtifactStore.search_artifact` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `ArtifactStore.write_bytes` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `ArtifactStore.write_text` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `AttemptRecord.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `AttemptRecord.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `AttemptRecord.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `AttemptRecord.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `AttemptRecord.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `AttemptRecord.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `AuditEvent.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `AuditEvent.to_dict` | [SDK](SDK.md#data-contract) | [x] |
| `AuditSink.record` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `BranchReplacement.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `BranchReplacement.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `BranchReplacement.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `BranchReplacement.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `BranchReplacement.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `BranchReplacement.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `CandidateOutput.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `CandidateOutput.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `CandidateOutput.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `CandidateOutput.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `CandidateOutput.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `CandidateOutput.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `Checkpoint.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `Checkpoint.fork_blocker` | [资源契约](API_COVERAGE.md#checkpoint-contract) | [x] |
| `Checkpoint.forkable` | [资源契约](API_COVERAGE.md#checkpoint-contract) | [x] |
| `Checkpoint.from_dict` | [资源契约](API_COVERAGE.md#checkpoint-contract) | [x] |
| `Checkpoint.to_dict` | [资源契约](API_COVERAGE.md#checkpoint-contract) | [x] |
| `CheckpointStore.delete_run` | [资源契约](API_COVERAGE.md#checkpoint-contract) | [x] |
| `CheckpointStore.find_latest_checkpoint` | [资源契约](API_COVERAGE.md#checkpoint-contract) | [x] |
| `CheckpointStore.get_latest_checkpoint` | [资源契约](API_COVERAGE.md#checkpoint-contract) | [x] |
| `CheckpointStore.list_checkpoints` | [资源契约](API_COVERAGE.md#checkpoint-contract) | [x] |
| `CheckpointStore.list_runs` | [资源契约](API_COVERAGE.md#checkpoint-contract) | [x] |
| `CheckpointStore.save_checkpoint` | [资源契约](API_COVERAGE.md#checkpoint-contract) | [x] |
| `CheckpointStoreStats.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `CommandExecutor.run` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `CommandResult.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `CommandSpec.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `CompactionState.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `ConcurrencyConfig.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `Constraint.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `Constraint.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `Constraint.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `Constraint.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `Constraint.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `Constraint.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `ContextManifest.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `ContextManifest.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `ContextManifest.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `ContextManifest.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `ContextManifest.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `ContextManifest.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `EffectObservation.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `EffectObservation.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `EffectObservation.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `EffectObservation.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `EffectObservation.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `EffectObservation.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `Event.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `Event.cancelled` | [SDK](SDK.md#data-contract) | [x] |
| `Event.cost_update` | [SDK](SDK.md#data-contract) | [x] |
| `Event.delta` | [SDK](SDK.md#data-contract) | [x] |
| `Event.done` | [SDK](SDK.md#data-contract) | [x] |
| `Event.error` | [SDK](SDK.md#data-contract) | [x] |
| `Event.plan_created` | [SDK](SDK.md#data-contract) | [x] |
| `Event.state_change` | [SDK](SDK.md#data-contract) | [x] |
| `Event.step_completed` | [SDK](SDK.md#data-contract) | [x] |
| `Event.step_start` | [SDK](SDK.md#data-contract) | [x] |
| `Event.sub_agent_complete` | [SDK](SDK.md#data-contract) | [x] |
| `Event.sub_agent_start` | [SDK](SDK.md#data-contract) | [x] |
| `Event.sub_agent_step` | [SDK](SDK.md#data-contract) | [x] |
| `Event.tool_args_preview` | [SDK](SDK.md#data-contract) | [x] |
| `Event.tool_call` | [SDK](SDK.md#data-contract) | [x] |
| `Event.tool_result` | [SDK](SDK.md#data-contract) | [x] |
| `ExecutionPolicy.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `ExecutionPolicy.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `ExecutionPolicy.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `ExecutionPolicy.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `ExecutionPolicy.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `ExecutionPolicy.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `FileTaskArtifactStore.__init__` | [资源契约](API_COVERAGE.md#adapter-constructor-contract) | [x] |
| `FileTaskArtifactStore.put` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `FileTaskArtifactStore.read` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `ForkCleanupResult.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `ForkFailure.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `ForkedRun.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `GitWorktreeProvider.__init__` | [资源契约](API_COVERAGE.md#adapter-constructor-contract) | [x] |
| `GitWorktreeProvider.integrate` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `GitWorktreeProvider.prepare` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `GitWorktreeProvider.release` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `GitWorktreeProvider.snapshot` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `Host.call_tool` | [SDK](SDK.md#manual-tool-call) | [x] |
| `Host.cancel_run` | [SDK](SDK.md#host-contract) | [x] |
| `Host.close` | [SDK](SDK.md#host-contract) | [x] |
| `Host.delete_session` | [SDK](SDK.md#host-contract) | [x] |
| `Host.find_agent` | [SDK](SDK.md#host-contract) | [x] |
| `Host.get_agent` | [SDK](SDK.md#host-contract) | [x] |
| `Host.list_agents` | [SDK](SDK.md#host-contract) | [x] |
| `Host.load_agent_template` | [SDK](SDK.md#host-contract) | [x] |
| `Host.tasks` | [SDK](SDK.md#host-contract) | [x] |
| `Host.unload_agent` | [SDK](SDK.md#host-contract) | [x] |
| `HostServices.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `InMemoryArtifactStore.__init__` | [资源契约](API_COVERAGE.md#adapter-constructor-contract) | [x] |
| `InMemoryArtifactStore.collect_garbage` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `InMemoryArtifactStore.delete_artifact` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `InMemoryArtifactStore.delete_run_artifacts` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `InMemoryArtifactStore.find_artifact` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `InMemoryArtifactStore.get_artifact` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `InMemoryArtifactStore.get_stats` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `InMemoryArtifactStore.read_artifact` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `InMemoryArtifactStore.read_artifact_page` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `InMemoryArtifactStore.register_file` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `InMemoryArtifactStore.search_artifact` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `InMemoryArtifactStore.write_bytes` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `InMemoryArtifactStore.write_text` | [资源契约](API_COVERAGE.md#artifact-contract) | [x] |
| `InMemoryAuditSink.__init__` | [资源契约](API_COVERAGE.md#adapter-constructor-contract) | [x] |
| `InMemoryAuditSink.count` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InMemoryAuditSink.list_events` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InMemoryAuditSink.record` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InMemoryCheckpointStore.__init__` | [资源契约](API_COVERAGE.md#adapter-constructor-contract) | [x] |
| `InMemoryCheckpointStore.delete_run` | [资源契约](API_COVERAGE.md#checkpoint-contract) | [x] |
| `InMemoryCheckpointStore.find_latest_checkpoint` | [资源契约](API_COVERAGE.md#checkpoint-contract) | [x] |
| `InMemoryCheckpointStore.get_latest_checkpoint` | [资源契约](API_COVERAGE.md#checkpoint-contract) | [x] |
| `InMemoryCheckpointStore.get_stats` | [资源契约](API_COVERAGE.md#checkpoint-contract) | [x] |
| `InMemoryCheckpointStore.list_checkpoints` | [资源契约](API_COVERAGE.md#checkpoint-contract) | [x] |
| `InMemoryCheckpointStore.list_runs` | [资源契约](API_COVERAGE.md#checkpoint-contract) | [x] |
| `InMemoryCheckpointStore.save_checkpoint` | [资源契约](API_COVERAGE.md#checkpoint-contract) | [x] |
| `InMemoryKVStore.__init__` | [资源契约](API_COVERAGE.md#adapter-constructor-contract) | [x] |
| `InMemoryKVStore.delete_value` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InMemoryKVStore.find_value` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InMemoryKVStore.get_value` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InMemoryKVStore.list_keys` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InMemoryKVStore.set_value` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InMemoryMessageBus.__init__` | [资源契约](API_COVERAGE.md#adapter-constructor-contract) | [x] |
| `InMemoryMessageBus.close` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InMemoryMessageBus.publish` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InMemoryMessageBus.request` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InMemoryMessageBus.subscribe` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InMemoryMessagePersistence.__init__` | [资源契约](API_COVERAGE.md#adapter-constructor-contract) | [x] |
| `InMemoryMessagePersistence.clear` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InMemoryMessagePersistence.delete` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InMemoryMessagePersistence.load` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InMemoryMessagePersistence.save` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InMemorySpanStore.__init__` | [资源契约](API_COVERAGE.md#adapter-constructor-contract) | [x] |
| `InMemorySpanStore.query_by_session` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InMemorySpanStore.query_by_trace` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InMemorySpanStore.save_span` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InMemoryTaskArtifactStore.__init__` | [资源契约](API_COVERAGE.md#adapter-constructor-contract) | [x] |
| `InMemoryTaskArtifactStore.put` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `InMemoryTaskArtifactStore.read` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `InMemoryTaskStore.__init__` | [资源契约](API_COVERAGE.md#adapter-constructor-contract) | [x] |
| `InMemoryTaskStore.read` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `InMemoryTaskStore.transact` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `InMemoryVectorStore.__init__` | [资源契约](API_COVERAGE.md#adapter-constructor-contract) | [x] |
| `InMemoryVectorStore.add` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InMemoryVectorStore.delete` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InMemoryVectorStore.search` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `InputProvider.process` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `InputProviderResult.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `InteractionChannel.__aiter__` | [SDK](SDK.md#interaction-contract) | [x] |
| `InteractionChannel.__anext__` | [SDK](SDK.md#interaction-contract) | [x] |
| `InteractionChannel.__init__` | [资源契约](API_COVERAGE.md#adapter-constructor-contract) | [x] |
| `InteractionChannel.closed` | [SDK](SDK.md#interaction-contract) | [x] |
| `InteractionChannel.reply_to_request` | [SDK](SDK.md#interaction-contract) | [x] |
| `InteractionChannel.request_interaction` | [SDK](SDK.md#data-contract) | [x] |
| `KVStore.delete_value` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `KVStore.find_value` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `KVStore.get_value` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `KVStore.list_keys` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `KVStore.set_value` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `LLMConfig.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `LLMMessage.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `LLMMessage.to_dict` | [SDK](SDK.md#data-contract) | [x] |
| `LLMProvider.ask` | [SDK](SDK.md#registry-model-contract) | [x] |
| `LLMProvider.chat` | [SDK](SDK.md#registry-model-contract) | [x] |
| `LLMProvider.close` | [SDK](SDK.md#registry-model-contract) | [x] |
| `LLMProvider.model` | [SDK](SDK.md#property-contract) | [x] |
| `LLMProvider.stream` | [SDK](SDK.md#registry-model-contract) | [x] |
| `LLMProvider.tool_name_mapping` | [SDK](SDK.md#property-contract) | [x] |
| `LLMResponse.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `LLMStreamChunk.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `LLMUsage.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `MessageBus.publish` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `MessageBus.request` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `MessageBus.subscribe` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `MessagePersistence.clear` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `MessagePersistence.delete` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `MessagePersistence.load` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `MessagePersistence.save` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `OpenAIClient.__init__` | [SDK](SDK.md#registry-model-contract) | [x] |
| `OpenAIClient.ask` | [SDK](SDK.md#registry-model-contract) | [x] |
| `OpenAIClient.chat` | [SDK](SDK.md#registry-model-contract) | [x] |
| `OpenAIClient.close` | [SDK](SDK.md#registry-model-contract) | [x] |
| `OpenAIClient.model` | [SDK](SDK.md#property-contract) | [x] |
| `OpenAIClient.stream` | [SDK](SDK.md#registry-model-contract) | [x] |
| `OpenAIClient.tool_name_mapping` | [SDK](SDK.md#property-contract) | [x] |
| `PluginRegistry.__contains__` | [SDK](SDK.md#data-contract) | [x] |
| `PluginRegistry.__init__` | [资源契约](API_COVERAGE.md#adapter-constructor-contract) | [x] |
| `PluginRegistry.create_plugin` | [SDK](SDK.md#registry-model-contract) | [x] |
| `PluginRegistry.find_factory` | [SDK](SDK.md#registry-model-contract) | [x] |
| `PluginRegistry.get_factory` | [SDK](SDK.md#registry-model-contract) | [x] |
| `PluginRegistry.get_plugin_config_schema` | [SDK](SDK.md#registry-model-contract) | [x] |
| `PluginRegistry.get_plugin_declaration` | [SDK](SDK.md#registry-model-contract) | [x] |
| `PluginRegistry.get_plugin_dependencies` | [SDK](SDK.md#registry-model-contract) | [x] |
| `PluginRegistry.get_plugin_manifest` | [SDK](SDK.md#registry-model-contract) | [x] |
| `PluginRegistry.list_plugin_config_schemas` | [SDK](SDK.md#registry-model-contract) | [x] |
| `PluginRegistry.list_plugin_ids` | [SDK](SDK.md#registry-model-contract) | [x] |
| `PluginRegistry.register_factory` | [SDK](SDK.md#registry-model-contract) | [x] |
| `PluginRegistry.register_plugin` | [SDK](SDK.md#registry-model-contract) | [x] |
| `PluginRegistry.register_plugins` | [SDK](SDK.md#registry-model-contract) | [x] |
| `PolicyDecision.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `PolicyDecision.to_error` | [SDK](SDK.md#data-contract) | [x] |
| `PolicyEvaluator.evaluate` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `PolicyRequest.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `RateLimitedProvider.__init__` | [SDK](SDK.md#model-config-contract) | [x] |
| `RateLimitedProvider.ask` | [SDK](SDK.md#registry-model-contract) | [x] |
| `RateLimitedProvider.chat` | [SDK](SDK.md#registry-model-contract) | [x] |
| `RateLimitedProvider.close` | [SDK](SDK.md#registry-model-contract) | [x] |
| `RateLimitedProvider.inner` | [SDK](SDK.md#property-contract) | [x] |
| `RateLimitedProvider.model` | [SDK](SDK.md#property-contract) | [x] |
| `RateLimitedProvider.stream` | [SDK](SDK.md#registry-model-contract) | [x] |
| `RateLimitedProvider.tool_name_mapping` | [SDK](SDK.md#property-contract) | [x] |
| `ReconciliationApproval.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationApproval.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationApproval.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationApproval.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationApproval.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationApproval.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationEvidence.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationEvidence.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationEvidence.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationEvidence.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationEvidence.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationEvidence.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationProposal.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationProposal.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationProposal.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationProposal.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationProposal.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationProposal.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationRecord.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationRecord.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationRecord.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationRecord.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationRecord.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationRecord.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationRun.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationRun.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationRun.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationRun.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationRun.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `ReconciliationRun.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementCheck.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementCheck.is_current` | [SDK](SDK.md#property-contract) | [x] |
| `RequirementCheck.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementCheck.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementCheck.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementCheck.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementCheck.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementRef.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementRef.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementRef.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementRef.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementRef.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementRef.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementRevision.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementRevision.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementRevision.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementRevision.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementRevision.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementRevision.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementVersion.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementVersion.is_current` | [SDK](SDK.md#property-contract) | [x] |
| `RequirementVersion.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementVersion.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementVersion.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementVersion.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `RequirementVersion.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `Requirements.create` | [SDK](SDK.md#task-contract) | [x] |
| `Requirements.get_latest` | [SDK](SDK.md#task-contract) | [x] |
| `Requirements.get_revision` | [SDK](SDK.md#task-contract) | [x] |
| `Requirements.revise` | [SDK](SDK.md#task-contract) | [x] |
| `RewindResult.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `RunCancellation.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `RunOptions.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `RuntimeInitializationError.close` | [SDK](SDK.md#data-contract) | [x] |
| `SQLiteTaskStore.__init__` | [资源契约](API_COVERAGE.md#adapter-constructor-contract) | [x] |
| `SQLiteTaskStore.initialize` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `SQLiteTaskStore.read` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `SQLiteTaskStore.transact` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `Session.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `Session.add_message` | [SDK](SDK.md#data-contract) | [x] |
| `Session.clear` | [SDK](SDK.md#data-contract) | [x] |
| `Session.from_dict` | [SDK](SDK.md#data-contract) | [x] |
| `Session.to_dict` | [SDK](SDK.md#data-contract) | [x] |
| `SpanStore.query_by_session` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `SpanStore.query_by_trace` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `SpanStore.save_span` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `StrategyDescription.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `TaskArtifactStore.put` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `TaskArtifactStore.read` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `TaskContract.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskContract.digest` | [SDK](SDK.md#property-contract) | [x] |
| `TaskContract.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskContract.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskContract.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskContract.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskContract.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskEffect.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskEffect.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskEffect.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskEffect.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskEffect.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskEffect.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskEvent.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskEvent.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskEvent.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskEvent.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskEvent.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskEvent.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskLease.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskLease.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskLease.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskLease.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskLease.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskLease.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskRecord.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskRecord.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskRecord.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskRecord.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskRecord.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskRecord.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskResources.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `TaskResult.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskResult.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskResult.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskResult.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskResult.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskResult.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskRunIdentity.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `TaskRunOptionsFactory.__call__` | [SDK](SDK.md#data-contract) | [x] |
| `TaskRuntime.cancel_task` | [SDK](SDK.md#task-contract) | [x] |
| `TaskRuntime.check_requirements` | [SDK](SDK.md#task-contract) | [x] |
| `TaskRuntime.execute_task` | [SDK](SDK.md#task-contract) | [x] |
| `TaskRuntime.execute_tasks` | [SDK](SDK.md#task-contract) | [x] |
| `TaskRuntime.find_task` | [SDK](SDK.md#task-contract) | [x] |
| `TaskRuntime.get_task` | [SDK](SDK.md#task-contract) | [x] |
| `TaskRuntime.get_task_events` | [SDK](SDK.md#task-contract) | [x] |
| `TaskRuntime.reconcile_effects` | [SDK](SDK.md#task-contract) | [x] |
| `TaskRuntime.recover_tasks` | [SDK](SDK.md#task-contract) | [x] |
| `TaskRuntime.release_workspace` | [SDK](SDK.md#task-contract) | [x] |
| `TaskRuntime.requirements` | [SDK](SDK.md#property-contract) | [x] |
| `TaskRuntime.run_workers` | [SDK](SDK.md#task-contract) | [x] |
| `TaskRuntime.submit_task` | [SDK](SDK.md#task-contract) | [x] |
| `TaskRuntime.submit_tasks` | [SDK](SDK.md#task-contract) | [x] |
| `TaskRuntime.wait_task` | [SDK](SDK.md#task-contract) | [x] |
| `TaskStore.read` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `TaskStore.transact` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `TaskSubmission.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskSubmission.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskSubmission.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskSubmission.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskSubmission.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskSubmission.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `ToolArtifactRef.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `ToolArtifactRef.from_dict` | [SDK](SDK.md#data-contract) | [x] |
| `ToolArtifactRef.to_dict` | [SDK](SDK.md#data-contract) | [x] |
| `ToolCatalog.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `ToolCatalog.find_tool` | [SDK](SDK.md#agent-contract) | [x] |
| `ToolCatalog.get_tool` | [SDK](SDK.md#agent-contract) | [x] |
| `ToolCatalog.list_tools` | [SDK](SDK.md#agent-contract) | [x] |
| `ToolCallError.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `ToolCallOptions.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `ToolCallResult.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `ToolCallResult.to_dict` | [SDK](SDK.md#data-contract) | [x] |
| `ConfigAvailability.__init__` | [SDK](SDK.md#tool-declaration-contract) | [x] |
| `ResourceAvailability.__init__` | [SDK](SDK.md#tool-declaration-contract) | [x] |
| `ToolDescription.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `ToolNameMappingConfig.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `ToolObservation.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `ToolObservation.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `ToolObservation.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `ToolObservation.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `ToolObservation.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `ToolObservation.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `VectorStore.add` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `VectorStore.delete` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `VectorStore.search` | [资源契约](API_COVERAGE.md#storage-contract) | [x] |
| `VerificationInput.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `VerificationRecord.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `VerificationRecord.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `VerificationRecord.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `VerificationRecord.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `VerificationRecord.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `VerificationRecord.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `Verifier.__call__` | [SDK](SDK.md#registry-model-contract) | [x] |
| `VerifierRegistry.__init__` | [资源契约](API_COVERAGE.md#adapter-constructor-contract) | [x] |
| `VerifierRegistry.get_verifier` | [SDK](SDK.md#registry-model-contract) | [x] |
| `VerifierRegistry.register_verifier` | [SDK](SDK.md#registry-model-contract) | [x] |
| `WorkspaceHandle.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `WorkspaceProvider.integrate` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `WorkspaceProvider.prepare` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `WorkspaceProvider.release` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `WorkspaceProvider.snapshot` | [资源契约](API_COVERAGE.md#task-resource-contract) | [x] |
| `WorkspaceRecord.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `WorkspaceRecord.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `WorkspaceRecord.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `WorkspaceRecord.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `WorkspaceRecord.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `WorkspaceRecord.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `WorkspaceSpec.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `WorkspaceSpec.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `WorkspaceSpec.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `WorkspaceSpec.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `WorkspaceSpec.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `WorkspaceSpec.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `canonical_json` | [SDK](SDK.md#registry-model-contract) | [x] |
| `create_host` | [SDK](SDK.md#host-contract) | [x] |
| `fork_failure_of` | [SDK](SDK.md#data-contract) | [x] |
| `result_hash` | [SDK](SDK.md#registry-model-contract) | [x] |
| `task_runtime_plugin` | [SDK](SDK.md#data-contract) | [x] |
| `WorkspaceCommandExecutor.__init__` | [SDK](SDK.md#workspace-command-contract) | [x] |
| `WorkspaceCommandExecutor.run` | [SDK](SDK.md#workspace-command-contract) | [x] |
| `ToolDeclaration.__init__` | [SDK](SDK.md#tool-declaration-contract) | [x] |
| `CapabilityDeclaration.__init__` | [SDK](SDK.md#tool-declaration-contract) | [x] |
| `PluginDeclaration.__init__` | [SDK](SDK.md#tool-declaration-contract) | [x] |

| `AgentConfigIssue.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `Host.is_run_active` | [SDK](SDK.md#host-contract) | [x] |
| `Host.validate_agent_config` | [SDK](SDK.md#host-contract) | [x] |
| `ModelCallContext.__init__` | [SDK](SDK.md#constructor-contract) | [x] |
| `TaskAgentResolver.__call__` | [SDK](SDK.md#constructor-contract) | [x] |
| `TaskPage.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskPage.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskPage.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskPage.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskPage.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskPage.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskQuery.__init__` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskQuery.model_copy` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskQuery.model_dump` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskQuery.model_dump_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskQuery.model_validate` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskQuery.model_validate_json` | [SDK](SDK.md#task-data-contract) | [x] |
| `TaskRuntime.list_tasks` | [SDK](SDK.md#task-contract) | [x] |

## 插件对宿主开放的能力

本节、主宿主门面及下述 sidecar 应用包共同构成冻结范围。插件专属能力唯一入口为 `plugins.<分类路径>.<插件目录>.host` 的显式 `__all__`；注册类继续从 `axc_agent_engine.host` 导入，不在各插件 host 重复导出。分类目录可任意嵌套，清单 ID 独立于模块路径；以下表格记录当前确切导入位置。宿主 host 导出不自动成为跨插件服务协议，插件间仍须声明公共契约与服务依赖。底层协议及私有实现的物理路径不是宿主契约。4.0.0 的冻结范围包括名称、输入字段、签名、默认值、返回、异常和副作用。

| 公开模块 | 公开接口 | 宿主职责与逐接口契约 | 异常说明已核对 |
| --- | --- | --- | --- |
| `axc_agent_engine.plugins.general.coordination.sessions.host` | `CALLER_STATES`, `NOTICE_STATUSES`, `SessionCaller`, `SessionInfo`, `SessionMessage`, `SessionService`, `build_notice_id`, `decide_notice_delivery`, `format_completion_notice` | [资源注入、独立操作与返回/异常/副作用](../axc_agent_engine/plugins/general/coordination/sessions/README.zh-CN.md) | [x] |
| `axc_agent_engine.plugins.general.context.graph.host` | `GraphConfig`, `GraphSearchResult`, `GraphService`, `GraphStore`, `GraphWriteRejected`, `InMemoryGraphStore` | [资源注入、独立操作与返回/异常/副作用](../axc_agent_engine/plugins/general/context/graph/README.zh-CN.md) | [x] |
| `axc_agent_engine.plugins.general.context.knowledge.host` | `Chunk`, `DocumentParser`, `EmbeddingClient`, `ExternalEmbeddingKnowledgeIndex`, `IngestionResult`, `KnowledgeDocument`, `KnowledgeFilter`, `KnowledgeIndex`, `KnowledgeSearchRequest`, `KnowledgeSearchResponse`, `LocalFileIngestionPipeline`, `PdfDocumentParser`, `QueryRewriter`, `Reranker`, `RetrievalResult`, `RetrievalTrace`, `SemanticChunker`, `SourceDocument`, `TextDocumentParser`, `WenSuoKnowledgeIndex` | [资源注入、独立操作与返回/异常/副作用](../axc_agent_engine/plugins/general/context/knowledge/README.zh-CN.md) | [x] |
| `axc_agent_engine.plugins.general.integration.mcp.host` | `MCPApplicationError`, `MCPConnection`, `MCPConnectionConfig`, `MCPTool`, `MCPTransportError` | [资源注入、独立操作与返回/异常/副作用](../axc_agent_engine/plugins/general/integration/mcp/README.zh-CN.md) | [x] |
| `axc_agent_engine.plugins.general.integration.skill.host` | `SkillCatalog`, `SkillDefinition` | [资源注入、独立操作与返回/异常/副作用](../axc_agent_engine/plugins/general/integration/skill/README.zh-CN.md) | [x] |
| `axc_agent_engine.plugins.general.context.compress.host` | `CompressionBoundary`, `CompressionBoundaryStore`, `InMemoryCompressionBoundaryStore`, `KVCompressionBoundaryStore`, `RecallMatch`, `RecallResource` | [资源注入、独立操作与返回/异常/副作用](../axc_agent_engine/plugins/general/context/compress/README.zh-CN.md) | [x] |
| `axc_agent_engine.plugins.general.observability.tracing.host` | `TraceExporter` | [资源注入、独立操作与返回/异常/副作用](../axc_agent_engine/plugins/general/observability/tracing/README.zh-CN.md) | [x] |
| `axc_agent_engine.plugins.general.output.output_format.host` | `OutputContractError` | [资源注入、独立操作与返回/异常/副作用](../axc_agent_engine/plugins/general/output/output_format/README.zh-CN.md) | [x] |

其余插件不额外创建 host 空壳：

| 插件 | 宿主公开入口与职责 |
| --- | --- |
| memory | 主门面 `MemoryPlugin`、`HostServices.kv_store`；明确注入外部 KV，抽取提示词和内部 MemoryService 不公开 |
| builtin_tools | 主门面 `BuiltinToolsPlugin`、`PluginRegistry`、`HostServices`、`CommandExecutor` / `WorkspaceCommandExecutor`；按声明的 loadable 生成 load，注入命令和附件资源 |
| webfetch | 主门面 `WebFetchPlugin`、`HostServices.artifact_store`；HTML 转换使用 `webfetch` extra，外部化正文需同时激活 `artifact_read` 或 `artifact_page`，无专属 `host.py` |
| human_in_the_loop | 主门面 `HumanInTheLoopPlugin`、`InteractionChannel`、`RunOptions`；宿主消费请求并回复审批/答案 |
| collaboration / swarm | 主门面注册类、任务记录、`TaskResources` / `TaskRuntime`；任务运行资源由宿主明确组装，不读取内部任务提示词 |
| hooks / risk_guard / safety / cost_statistics / repetition_guard / post_process / reflexion | 主门面各自注册类和公开配置声明；没有额外的宿主资源实现协议或独立服务 |
| react / por / eo | 主门面 `ReActPlugin` / `PORPlugin` / `EOPlugin`、`AgentModels`；通过 Agent 运行，规划及评估提示词是实现 |
| codeact / ptc | 主门面 `CodeActPlugin` / `PTCPlugin`、`ProgramExecutor`；按 [五模式入口](SDK.md#五种循环模式) 显式提供程序执行资源 |
| agent_runtime / model_runtime / tool_runtime / session_runtime | 主门面 Host、Agent、模型、工具与会话接口；内核装配协议在插件开发层，不要求普通宿主 import runtime 实现 |
| task_runtime | 主门面 `task_runtime_plugin`、`TaskResources`、`Requirements`、`TaskRuntime` 和任务 DTO；不公开调度器/提示词前缀 |
| workflow_runtime | 普通宿主使用主门面 Agent 的运行/续跑；自定义工作流工厂使用插件开发层 `plugins.runtime.workflow_runtime.workflow_runtime_plugin`，见插件开发文档 |

TASK_PROMPT_PREFIX、memory.EXTRACT_PROMPT、por.OBSERVE_PROMPT 都不在任何宿主公开模块的 `__all__` 中；examples 与 sidecar 不导入它们。宿主以公开任务/需求记录和会话数据交互，不把提示词文本当稳定协议。

### 独立 sidecar 应用包

sidecar 根为命名空间，不再聚合应用符号。以下各应用包 `__all__` 是唯一公开入口并纳入冻结；各子模块是实现路径。应用自己的返回语义以各应用 README 为准，不把主 SDK 的 get/find 命名规则套到独立应用的既有查询方法。

| 公开模块 | 公开接口 | 返回、异常与副作用 | 异常说明已核对 |
| --- | --- | --- | --- |
| `axc_agent_engine.sidecar.agent_selector` | `AgentProfile`, `AgentSelection`, `AgentSelector`, `SelectionRequest` | [应用契约](../axc_agent_engine/sidecar/agent_selector/README.md) | [x] |
| `axc_agent_engine.sidecar.cost_optimizer` | `CostBreakdown`, `CostEstimator`, `CostFinding`, `CostOptimizationReport`, `CostReportBuilder`, `CostSample`, `ModelPrice` | [应用契约](../axc_agent_engine/sidecar/cost_optimizer/README.md) | [x] |
| `axc_agent_engine.sidecar.distiller` | `DistillationReport`, `DistillationReportBuilder`, `DistilledRule`, `ExecutionTrace`, `TraceStep` | [应用契约](../axc_agent_engine/sidecar/distiller/README.md) | [x] |
| `axc_agent_engine.sidecar.failure_miner` | `FailureCluster`, `FailureMiningReport`, `FailureRecord`, `FailureReportBuilder`, `infer_failure_category`, `suggest_action` | [应用契约](../axc_agent_engine/sidecar/failure_miner/README.md) | [x] |
| `axc_agent_engine.sidecar.orchestration` | `OrchestrationPlan`, `OrchestrationService` | [应用契约](../axc_agent_engine/sidecar/orchestration/README.md) | [x] |
| `axc_agent_engine.sidecar.eval` | `AnnotationMatch`, `AnnotationMatcher`, `AnnotationReply`, `AnnotationStore`, `CaseOptionsFactory`, `EmbeddingProvider`, `EvalCase`, `EvalDataset`, `EvalReport`, `EvalResult`, `EvalRunContext`, `EvalRunner`, `EvalStore`, `InMemoryAnnotationStore`, `InMemoryEvalStore`, `LLMJudge`, `generate_report` | [应用契约](../axc_agent_engine/sidecar/eval/README.md) | [x] |
| `axc_agent_engine.sidecar.multi_agent` | `AllParallelScheduler`, `CausalChainStop`, `ConsensusStop`, `DebateScheduler`, `GoalReachedStop`, `MaxRoundsStop`, `MultiAgentEvent`, `MultiAgentEventType`, `MultiAgentSession`, `RedBlueScheduler`, `RoundRobinScheduler`, `Scheduler`, `SchedulerActorSelector`, `SessionConfig`, `SessionMode`, `SessionTurn`, `SharedContext`, `SimulationAgents`, `SimulationSession`, `StopCondition`, `SupervisorCommand`, `SupervisorScheduler` | [应用契约](../axc_agent_engine/sidecar/multi_agent/README.md) | [x] |
| `axc_agent_engine.sidecar.simulation` | `SIMULATION_MODE_ADAPTERS`, `ActionParseError`, `ActionParser`, `ActionType`, `ActorSelector`, `AgentAction`, `AgentPolicy`, `AgentPolicyAdapter`, `AgentProfile`, `AllActorsSelector`, `DefaultEnvironment`, `DefaultEvaluator`, `DefaultObservationBuilder`, `Environment`, `Evaluator`, `GeneratedSimulationReport`, `LLMSimulationReportGenerator`, `MaxStepsStopCondition`, `Observation`, `ObservationBuilder`, `RoundRobinActorSelector`, `Scenario`, `Scorecard`, `ScriptedPolicy`, `SimulationEvent`, `SimulationEventType`, `SimulationModeAdapter`, `SimulationReport`, `SimulationReportGenerator`, `SimulationRunContext`, `SimulationRunner`, `SimulationScheduling`, `SimulationStep`, `SimulationWorld`, `StateDelta`, `StopCondition`, `WorldState`, `apply_generated_report`, `get_simulation_mode_adapter` | [应用契约](../axc_agent_engine/sidecar/simulation/README.md) | [x] |

`tests/public/test_plugin_host_contract.py` 冻结这些模块的导出、数据字段、构造和方法签名，并要求每个导出通过公开路径被可执行测试使用；真实文件、MCP、宿主挂载与 sidecar 流程回归验证实际行为。测试与逐方法审读共同作为验收依据。

## 五模式及程序执行资源

`runtime.strategy` 选择 `react/por/eo/codeact/ptc`，五个插件公开独立清单和包含差异、重点、场景的说明。默认宿主预注册五种模式，自定义注册表保持显式注册。完整使用入口见 [SDK](SDK.md#五种循环模式)。

新增主门面插件 `EOPlugin/CodeActPlugin/PTCPlugin`；新增宿主资源 `ProgramExecutor.run(request, dispatch)` 与 DTO `ProgramRequest/ProgramResult`，参考实现 `LocalPythonProgramExecutor(python=...)`。执行器经 `program.executor` mount 注入，宿主负责隔离、进程生命周期、dispatch 取消与资源关闭；协议不隐式关闭外部资源。执行结果为 stdout/stderr/exit_code，非零退出码供模型修正，配置与基础设施异常原样传播。本地参考实现超时或取消回收进程组，超出输出预算抛 ValueError，不静默截断。模型生成的代码可修改宿主授权工作区，工具 SDK 的写入仍走现有回执记录。

`tests/acceptance/test_execution_modes.py` 覆盖公开组合和实际子进程/文件执行；`tests/public/host_api.json` 冻结新增名称、数据和资源协议。插件开发层 `ToolDefinition.orchestrates_tools` 的职责见 [迁移指南](MIGRATION.md#五种循环模式统一选择)。

<a id="program-execution-contract"></a>

### 程序资源方法契约

| 方法 | 返回 | 失败与副作用 |
| --- | --- | --- |
| `ProgramRequest(code, workspace, timeout=60, max_output_bytes=65536)` | 不可变请求 | 描述程序和执行预算，不启动进程 |
| `ProgramResult(stdout, stderr, exit_code)` | 不可变结果 | 保存输出及退出码，不执行任何代码 |
| `ProgramExecutor.run(request, dispatch)` | 异步返回 ProgramResult | 在宿主隔离环境执行程序，调用 dispatch 前后须保留取消与权限边界；供应方异常原样传播 |
| `LocalPythonProgramExecutor(python=None)` | 本地适配器 | None 使用当前 Python；构造不启动子进程，执行时找不到程序报 OSError |
| `LocalPythonProgramExecutor.run(request, dispatch)` | 异步返回 ProgramResult | 实际创建本地进程；无文件/网络隔离；预算非法或输出超限 ValueError，超时 TimeoutError，取消传播；所有退出路径回收程序进程组 |

本地适配器捕获程序执行期间的 Python 打印、原生文件描述符输出及子进程继承的标准输出，与工具 RPC 帧分离；标准输出和错误输出按 UTF-8 增量解码，共享输出预算。程序内多线程 RPC 请求逐项配对响应；并发工具工作使用 `tools.batch`，仍受宿主工具并发限制。

| 入口 | 契约 | 已审查 |
| --- | --- | --- |
| `ProgramRequest.__init__` | [程序资源](API_COVERAGE.md#program-execution-contract) | [x] |
| `ProgramResult.__init__` | [程序资源](API_COVERAGE.md#program-execution-contract) | [x] |
| `ProgramExecutor.run` | [程序资源](API_COVERAGE.md#program-execution-contract) | [x] |
| `LocalPythonProgramExecutor.__init__` | [程序资源](API_COVERAGE.md#program-execution-contract) | [x] |
| `LocalPythonProgramExecutor.run` | [程序资源](API_COVERAGE.md#program-execution-contract) | [x] |

任务工作区的 `WorkspaceHandle.program_executor` 可提供专属程序执行器；`GitWorktreeProvider(..., program_executor_factory=...)` 按契约和工作区根路径创建它。任务程序不使用 Agent 全局 mount 绕过工作区资源要求。`contains_effects` 仍是宿主对隔离范围的明确保证，本地适配器不能据此自动宣称隔离。

## 视频项目与协作编辑专属宿主接口

新增编辑协议按本次授权开放；下列模块及 DTO/方法纳入插件宿主契约快照，主门面不重复导出。返回、异常、事务及资源归属见[项目插件契约](../axc_agent_engine/plugins/video/video_project/README.zh-CN.md#编辑器无关的编辑协议)。行为类的构造与注册 ID 属于宿主边界，生命周期 hook 归插件开发契约。

| 公开模块 | 显式导出 |
| --- | --- |
| `axc_agent_engine.plugins.video.video_project.host` | `EDITING`、`PROJECTS`、`Annotation`、`Asset`、`Character`、`Clip`、`EditCommand`、`EditReceipt`、`EditState`、`Project`、`ProjectEditingPort`、`ProjectPort`、`Revision`、`SQLiteProjectStore`、`Scene`、`Shot`、`VideoProjectPlugin`、`editing_protocol`、`project_editing_plugin`、`project_plugin` |
| `axc_agent_engine.plugins.video.video_editing.host` | `VideoEditingPlugin` |

## 媒体与游戏宿主接口冻结

以下现有接口一并纳入冻结检查，不改变签名、默认值或资源归属。检查按实际插件清单发现显式 `host.__all__`，新增导出必须同步快照、可执行测试及本表；开发扫描不参与运行时装配。

| 模块 | 公开名称 |
| --- | --- |
| `axc_agent_engine.plugins.game.game_services.host` | `GAME_DATA`、`GameDataPort`、`Player`、`Room`、`SQLiteGameData`、`game_data_plugin` |
| `axc_agent_engine.plugins.game.game_studio.host` | `GameStudioPlugin` |
| `axc_agent_engine.plugins.game.godot.host` | `GODOT`、`GODOT_RULE_SCHEMA`、`GodotEvidence`、`GodotExport`、`GodotPort`、`GodotRun`、`GodotStep`、`GodotTest`、`godot_plugin`、`godot_verifier` |
| `axc_agent_engine.plugins.general.development.app_project.host` | `PROJECTS`、`CommitRequest`、`ProjectPort`、`SQLiteSourceStore`、`SourceArchive`、`SourceFile`、`SourceRevision`、`project_plugin` |
| `axc_agent_engine.plugins.general.development.app_release.host` | `RELEASES`、`DirectoryPublisher`、`Publication`、`Publisher`、`Release`、`ReleasePort`、`ReleaseRequest`、`release_plugin` |
| `axc_agent_engine.plugins.general.development.app_runtime.host` | `RUNTIME`、`CommandRequest`、`LaunchSpec`、`LocalProcessDriver`、`ProcessDriver`、`ProcessHandle`、`ProcessRecord`、`RuntimePort`、`runtime_plugin`、`static_launch` |
| `axc_agent_engine.plugins.general.testing.interaction_test.host` | `INTERACTION`、`INTERACTION_RULE_SCHEMA`、`Assertion`、`Capture`、`Interaction`、`InteractionDriver`、`InteractionPort`、`InteractionSession`、`Observation`、`PlaywrightDriver`、`SessionSpec`、`TestEvidence`、`TestPlan`、`TestStep`、`interaction_plugin`、`interaction_verifier` |
| `axc_agent_engine.plugins.media.media_assets.host` | `ASSETS`、`AssetImport`、`AssetLibraryPort`、`AssetRecord`、`MediaAssetsPlugin`、`SQLiteAssetStore`、`assets_plugin` |
| `axc_agent_engine.plugins.media.media_generation.host` | `GENERATION`、`GENERATION_BATCHES`、`CatalogProvider`、`GenerationBatch`、`GenerationBatchPort`、`GenerationJob`、`GenerationObservation`、`GenerationPort`、`GenerationProposal`、`GenerationProvider`、`GenerationRequest`、`GenerationResult`、`GenerationService`、`MediaGenerationPlugin`、`ModelCapability`、`Quote`、`SQLiteJobStore`、`generation_batches_plugin`、`generation_plugin` |
| `axc_agent_engine.plugins.media.media_processing.host` | `PROCESSING`、`TRANSFORMS`、`Caption`、`CaptionFileRequest`、`CaptionStyle`、`ContactSheetRequest`、`CropRegion`、`ExportBundleRequest`、`FFmpegProcessor`、`ImageMark`、`ImageRegion`、`ImageRequest`、`MediaInfo`、`MediaProcessingPlugin`、`MediaTrack`、`MediaTransformPort`、`Placement`、`ProcessingPort`、`RenderClip`、`RenderSpec`、`Timeline`、`TimelineClip`、`TimelineEdit`、`apply_timeline_edit`、`export_fcpxml`、`format_captions`、`parse_captions`、`processing_plugin`、`resegment_captions`、`transforms_plugin` |
| `axc_agent_engine.plugins.media.media_review.host` | `REVIEW`、`Finding`、`FindingLocation`、`MediaReviewPlugin`、`ReviewPort`、`ReviewReport`、`ReviewRules`、`SemanticReviewer`、`review_plugin` |
| `axc_agent_engine.plugins.media.media_transforms.host` | `MediaTransformsPlugin` |
| `axc_agent_engine.plugins.media.media_workflow.host` | `WORKFLOWS`、`MediaRecipe`、`MediaWorkflowPlugin`、`MediaWorkflowPort`、`RecipeRevision`、`RecipeRun`、`RecipeStep`、`SQLiteRecipeStore`、`StepReceipt`、`workflows_plugin` |
| `axc_agent_engine.plugins.video.video_creative.host` | `VideoCreativePlugin` |
| `axc_agent_engine.plugins.video.video_production.host` | `PRODUCTION`、`PRODUCTION_RULE_SCHEMA`、`ProductionPort`、`ProductionRecord`、`ProductionSpec`、`SQLiteProductionStore`、`VideoProductionPlugin`、`production_plugin`、`production_verifier` |

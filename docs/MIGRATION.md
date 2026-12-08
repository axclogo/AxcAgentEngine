# 升级到 4.0.0

从已发布的 3.3.2 升级时，需要同时迁移宿主入口、插件导入、资源挂载和配置。旧名称与兼容别名不保留；本地 `3.4.0+cancel.*` 制品仅用于联调，正式依赖改为 `axc-agent-engine==4.0.0`。

## 媒体依赖

`media` extra 使用 `Pillow>=13,<14`，移除会锁定已知漏洞版本的 `<13` 上限。宿主如单独固定 Pillow，应同步更新并核对自身图片处理集成。

## 插件声明统一与工具手动调用

本次按授权重开公开接口，旧字段和旧入口直接删除，不保留别名、兼容壳或双实现。

| 旧用法 / 行为 | 当前用法 / 行为 |
| --- | --- |
| 插件中文名、英文名、用途说明写在 config_schema，与 manifest 重复 | 名称和用途只从 manifest 的 `name`、`name_en`、`description`、`description_en` 读取；config_schema 只声明配置字段 |
| `PluginDeclaration.kind="behavior" / "strategy"` | `PluginDeclaration.category="strategy" / "resource" / "capability"`；宿主按类别分组，不再维护插件名单 |
| `ToolDeclaration.condition` 自由文本 | `availability=ConfigAvailability(...)` 或 `ResourceAvailability(...)`；注册表校验引用真实存在 |
| `ToolDeclaration` 只有显示名和说明，没有参数与调用方式 | `display_name_en`、`parameters`、`invocation`、`availability` 均为必填字段；不再接受 `condition` |
| 工具参数只能在插件实例内取得 | `PluginRegistry.get_plugin_declaration(name, config=...)` 返回完整 `parameters`、`invocation` 和 `availability`；`Agent.tools.list_tools()` 返回实例实际工具的完整声明、授权状态与 `plugin_name` |
| `ToolDefinition` 重复声明显示名、说明、参数、能力和风险 | `ToolDefinition` 只接受 `declaration` 与执行策略，元数据通过声明只读投影；用 `ToolDefinition.from_declaration(declaration, ToolExecution(...))` 构造，执行函数、超时、校验回调等仍由插件提供，注册时核对声明一致性；`register_many(tools, plugin_name=...)` 记录工具来源 |
| 必需资源漏声明或读取未声明资源 | 在 `required_resources` / `optional_resources` 完整声明；graph、knowledge、sessions 分别补 `graph.store`、`knowledge.index`、`sessions.service`，未声明访问抛 `UndeclaredResourceError` |
| 只能由模型发起工具调用 | `await agent.call_tool(name, arguments, options=ToolCallOptions(...))`；standalone 工具用 `await host.call_tool(plugin, name, arguments, config=..., workspace=..., options=...)` |
| 手动调用需要模拟模型消息或绕过管线 | 直接调用公开入口；共用参数、授权、审批、钩子、超时、审计和取消，不调用模型 |
| 工具调用结果由宿主自行拼接 | `ToolCallResult` / `ToolCallError`，含运行 ID、调用 ID、内容、错误码、耗时和产物引用；`to_dict()` 用于持久化 |
| 审批请求没有自检状态，审批回复没有决定来源 | 请求新增 `explanation`、`self_checked`；回复使用 `decision_source="human" / "strategy"`，需要自检时设置 `self_check_required=True` |
| `ask_human` 只有 question/options | 新增 `self_check_token`；开启自检后首次调用返回准则和一次性编号，带有效编号重新提交才向人发布 |
| `request_closed.reason` 只有 timeout/run_cancelled/run_finished | 新增 `self_check_required`，表示宿主要求 Agent 先自检 |

`ToolCallOptions` 从 `axc_agent_engine.host` 导入，字段为 `run_id`、`interaction_channel`、`initiator="human"` 和 `metadata`。`metadata` 用于宿主可信身份与审计归属，不能授予工具权限；引擎强制人工发起身份。需要会话类工具的宿主提供 `metadata["session_id"]`。手动调用及其审批不触发自检，但仍走正常授权、审批与并发准入。运行 ID 和会话身份在等待并发槽前快照并登记；排队期间可查询、可取消，之后修改 `metadata` 不会改变本次调用的准入身份。显式提供非法或空 `session_id` 会失败，只有完全缺省时才使用 `run_id`。

`Host.plugin_registry` 已删除；宿主在 `create_host(plugin_registry=...)` 时保留并显式使用注册表。standalone 插件不得声明硬插件依赖。注册表与 `Agent.tools` 返回的声明是深拷贝，修改嵌套参数 Schema 不会影响后续 Agent。工具重名直接失败，`register_many` / `register_late_many` 要么全部发布要么全部回滚。`@tool` 现在按类型标注生成 Schema，支持泛型、nullable 与 Literal；无法生成的嵌套 Schema 在装饰时失败。

删除单个 Agent 会话使用 `await host.delete_session(name, session_id)`。它不要求 Agent 已加载，也不会实例化 Agent 或调用模型；已加载时复用 Agent 的公开会话重置，未加载时通过同一会话工厂删除持久历史。不要自行拼接会话存储 scope。

完整返回、异常和停止语义见 [SDK](SDK.md#manual-tool-call)，声明字段见[插件声明](PLUGIN_DECLARATIONS.md)。

## human_in_the_loop 超时拆分

`human_in_the_loop.timeout` 删除，改为两个独立配置；旧值需要迁移到 `approval_timeout`。

| 旧配置 | 当前配置 |
| --- | --- |
| `timeout: 300` | `approval_timeout: 300` |
| 无独立提问超时 | `ask_human_timeout: 60` |

`ask_human` 超时不再返回错误，而是返回 `status=skipped` 的可持久化工具结果，指引 Agent 跳过依赖该回答的工作并继续其他任务。

## webfetch 插件

4.0.0 新增独立 `webfetch` 行为插件和主门面导出 `WebFetchPlugin`；旧版本没有对应入口，无需替换旧调用。

| 需求 | 当前接入 |
| --- | --- |
| HTML 转 Markdown / 可见文本提取 | 安装 `axc-agent-engine[webfetch]` |
| 注册工具 | `registry.register_plugin(WebFetchPlugin)` |
| YAML 启用 | `plugins.webfetch.enabled: true` |
| 授权 | `runtime.allowed_capabilities: [webfetch_read]` |
| 大正文外部化 | 注入 `HostServices.artifact_store`，并激活 `artifact_read` 或 `artifact_page`；缺少读取工具时明确失败 |

`webfetch` 与 `builtin_tools.http_request` 共用 SSRF 策略，但前者是只读网页内容工具，后者仍是通用 HTTP 客户端。

## 宿主原子停止意图

本次按用户授权扩展同一个 `TaskRuntime.cancel_task` 入口：`expected_version` 从 `int` 扩展为 `int | None`，仍是必填关键字参数；没有新入口、别名或兼容层。

| 场景 | 当前调用 |
| --- | --- |
| 用户点击停止，先读取 state_version 再 cancel，可能与初始化或进度更新竞争 | 删除该版本读取/冲突重试分支，直接 `await tasks.cancel_task(task_id, expected_version=None, reason="user_stop")` |
| 业务明确要求只取消某个已观察版本 | 保留整数 `expected_version`；过期仍抛 `TaskConflictError(REVISION_CONFLICT)` |
| 已结束或已请求取消的任务重复收到用户停止 | None 模式原样返回当前记录，不覆盖终态、原取消原因或未知效果；整数模式保留原严格状态校验 |

None 模式原子处理当前任务及事务内可见的后代，但仍只提交停止请求；宿主须等待原执行或 `host.close()` 完成，再关闭自己持有的资源。不存在的任务仍抛 `TaskNotFoundError`，不预留未来 ID；宿主先停止派发并收拢在途提交，再判断哪些任务已存在。排队或领取期间已确认取消的执行返回持久取消记录；取消等待者本身仍不等于取消任务。

自定义任务服务实现同步支持该参数语义；模型委派工具的 `TaskCancellation.expected_version` 仍为严格整数。本次未扩展工具权限、强制中断资源接口或修改其他公开参数。实际停止能力边界见[任务取消与副作用](TASK_RUNTIME.md#取消与副作用)。

## 知识库两种模式与资源收拢

默认检索模式为 `WenSuo-BGE`；第二种为 `External-Embedding`。4.0.0 调整知识库接口，旧名和兼容路径删除。

| 旧入口 / 行为 | 当前写法 / 行为 |
| --- | --- |
| 文索可关闭 dense | `WenSuo-BGE` 要求 `dense.enabled=true`，宿主准备 BGE 模型 |
| `InMemoryKnowledgeIndexStore(embedding_client=None, ...)` | `ExternalEmbeddingKnowledgeIndex(embedding_client, ...)`，模型必传；配置 `mode: External-Embedding` |
| `KnowledgeIndexStore` CRUD 协议 | `KnowledgeIndex` 只声明 `mode` 和异步 `search_with_trace(request)`；文档 CRUD 使用外部索引具体类型 |
| `HashEmbeddingClient` | 删除；宿主注入所选真实模型的 `EmbeddingClient`，不再提供伪语义向量 |
| `knowledge.documents`、`knowledge.embedding`、`knowledge.vector_store`、`knowledge.reranker` | 构造一个外部索引，将模型/重排器传给构造器，再只挂载 `knowledge.index`；自有数据库实现 `KnowledgeIndex` |
| YAML `sources`、`chunk_size`、`chunk_overlap`、`metadata` | 文索配置负责文索导入；外部模式由宿主使用 `LocalFileIngestionPipeline` 并检查导入错误，显式写入索引 |
| YAML `rerank`、`query_rewrite`、隐式 utility 模型调用 | 外部模式通过构造参数 `reranker`、`query_rewriter` 注入，文索使用自身配置；删除内置 LLM 策略及相关服务依赖 |
| 自定义索引 `search()`、列表/字典返回 | 声明与配置一致的 `mode`，实现 `search_with_trace()` 返回 `KnowledgeSearchResponse` |
| `set_documents(documents)` | 必须同时提供对齐的 `embeddings`；需要调用模型时使用 `await upsert_documents(documents)` |
| 未知 ID 的 `set_document_embedding` 静默忽略 | 抛 `KeyError`；维度不符、空向量、非有限数值抛 `ProviderContractError`，失败不发布更新 |
| 多来源合并、自动注入知识上下文 | 一次使用一个索引，由 `knowledge_search` 工具显式检索；返回中增加 `mode` |
| `examples.03_rag_agent.run_wensuo` | 合并至 `examples.03_rag_agent.run`，默认启用 BGE；传入外部索引可切换模式 |

同一模型用于文档及查询向量；换模型须重建向量。索引、模型仍由宿主拥有；关闭 Agent/Host 不关闭借用资源。具体调用见[知识库说明](../axc_agent_engine/plugins/general/context/knowledge/README.zh-CN.md)。

## 媒体生成行为合并

本次按用户批准的插件合并调整行为入口，生成服务契约与持久数据不变。

| 原用法 | 当前用法 |
| --- | --- |
| 注册 `GenerationBatchesPlugin`，或同时注册它与 `MediaGenerationPlugin` | 仅注册 `media_generation.host.MediaGenerationPlugin`，统一提供单作业和批次工具 |
| YAML 启用 `plugins.media_generation_batches` | 删除该键，改为 `plugins.media_generation: {enabled: true}`；仍需显式授予生成读写能力 |
| `MediaGenerationPlugin` 只需要单作业服务 | 现在同时要求 `media.generation.v1` 和 `media.generation.batches.v1`；缺任一服务激活即失败 |
| 仅为 Agent 挂载其中一个生成 runtime | 对同一个生成服务挂载 `generation_plugin(service)` 与 `generation_batches_plugin(service)`；自定义宿主显式提供两个对应契约 |

旧 `media_generation_batches` 插件目录、行为清单与类已删除，不保留导入或 YAML 别名。`media_generation_batches.runtime` 是原来就属于 `media_generation` 清单的批次 runtime 注册 ID，继续保留；两个 runtime 工厂和服务 ID 也不变，宿主无 Agent 场景仍可分别使用。工具名称/参数、预算授权职责、作业/批次 ID 和 SQLite 表结构不变，无需搬迁数据库。职责、装配与异常以[生成插件说明](../axc_agent_engine/plugins/media/media_generation/README.zh-CN.md#职责与装配边界)为准。

## 视频人机协作编辑协议

按本次统一视频接口的授权新增插件专属接口；主门面、原 `ProjectPort` 和 `video.projects.v1` 不变，无需替换已有普通项目 provider。

| 原调用/行为 | 协作编辑接入方式 |
| --- | --- |
| 仅用 `save` / `restore` 保存和恢复完整项目 | 初次仍用 `save(project, 0)`；人和 Agent 后续统一发送 `EditCommand`，一批编辑对应一个撤销单元 |
| 仅挂载 `project_plugin(store)` | 安装 `video-editing` 可选依赖，并额外挂载 `project_editing_plugin(store)`；SQLite 实现新增回执表，历史版本保留 |
| UI 和 Agent 各自保存工程或管理撤销 | 两者调用同一 `video.project_editing.v1`；通过 `edit_state` 获取版本及撤销/重做目标，使用共享线性历史 |
| Agent 调完整项目保存工具执行协作编辑 | 注册 `VideoEditingPlugin`，启用 `video_editing` 并授予所需读写能力；使用 `video_editing_apply` 等工具 |
| 编辑器序列化对象直接写进项目 | 宿主将编辑器状态映射为统一 Project 与 RFC 6902 patch；本次不包含 Twick 适配器或 OTIO 导入/导出 |

`video_project.host` 新增 `EDITING`、`EditCommand`、`EditReceipt`、`EditState`、`ProjectEditingPort`、`editing_protocol`、`project_editing_plugin`；`SQLiteProjectStore` 新增 `edit`、`edit_state`、`edit_history`。新 `video_editing.host` 导出 `VideoEditingPlugin`。继续使用完整 save、分镜编辑或 restore 会形成撤销历史边界，不会隐式覆盖协作编辑。详细契约与例子只维护在[项目插件说明](../axc_agent_engine/plugins/video/video_project/README.zh-CN.md#编辑器无关的编辑协议)。

## 开发版宿主接入契约修正

本次按宿主接入评估授权开放以下契约；不保留旧别名或兼容分支。

| 旧用法 / 行为 | 当前用法 / 行为 |
| --- | --- |
| execute_task 在核对改写记录后返回新记录，部分异常延迟核对 | 未知写入立即按规则核对；核对完成仍抛原异常，另用 get_task 查询记录 |
| run_workers 因单个 Agent 尝试失败整体退出 | 已持久失败继续其他任务；调度、持久化、验收、核对及清理错误仍退出 |
| 宿主直接扫描任务存储 | await host.tasks.list_tasks(TaskQuery(...))，读取 TaskPage.items / next_cursor |
| 用 cancel_run 或私有字段探测活跃状态 | host.is_run_active(run_id)，包括排队和取消收尾 |
| 解析 send_message 的 StateConflictError 文本 | 捕获 MessageDeliveryError，按 MessageDeliveryCode 分支；不存在仍 NotFoundError |
| task_runtime 只能查询已加载 Agent | 可给 TaskResources 注入 agent_resolver: TaskAgentResolver，异步返回 Agent；默认不变 |
| 保存配置前需创建 Agent | host.validate_agent_config(dict) 返回 AgentConfigIssue 列表，只做静态校验 |
| 用插件开发基类判断策略 | registry.get_plugin_declaration(id).category；required_services / required_resources 显示挂载要求 |
| 自定义 provider 只接收模型参数 | chat/stream 接收 context: ModelCallContext \| None；purpose 供本地路由和记账，不转发网络参数 |
| ApprovalRequest.risk_level 可缺失 | 生产方必须给出 safe/moderate/dangerous/blocked；通道拒绝缺失或非法值 |
| 正文、原因等使用 require_identifier | 插件开发改用 extensions.run_request.require_text；标识继续 require_identifier |

PluginDeclaration 使用 category、required_services、required_resources 和 optional_resources；TaskResources 新增 agent_resolver。任务列表的记录方法及新 DTO、异常均从 axc_agent_engine.host 导入。自定义配置校验不会执行插件初始化或探测文件/外部资源；静态通过不能替代真实装配。详细行为和异常见 [SDK](SDK.md) 与 [任务运行时](TASK_RUNTIME.md)。


[公开 SDK](SDK.md) · [能力覆盖清单](API_COVERAGE.md) · [工作方式](HOW_IT_WORKS.md)

本指南以 Git 提交 `596bfc8` 的 3.3.2 公开接口为起点，同时覆盖其后的插件基座开发版。本地 3.4.0 开发版的已授权接口调整统一纳入 4.0.0；它不是一个已发布的 PyPI 升级起点。旧名称、旧路径和旧参数已经移除，没有兼容别名。升级时一次性修改宿主、插件、示例及存储实现。

## knowledge 文索接入

此节说明文索最初接入的请求、结果与生命周期变化；索引类型及挂载的当前契约以上文“知识库两种模式与资源收拢”为准。其他接口保持各自冻结范围，不提供旧参数兼容转换。

| 原调用/行为 | 当前调用/行为 |
| --- | --- |
| KnowledgeSearchRequest.min_score 默认 0.0；工具省略阈值等同 0 | 默认改为 None；不指定阈值应省略参数或传 None。显式 0 仍是阈值，文索未启用重排时会报错 |
| 所有挂载结果按 score 再排序、再过滤 | KnowledgeSearchResponse 新增 ranked=False。返回 ranked=True 的后端负责最终顺序和阈值；当前仅使用 knowledge.index，不再做多来源合并 |
| KnowledgeSearchResponse 仅 results/trace | 新增 metadata={}，to_dict 总是包含 ranked 和 metadata；可保存空结果时的后端状态 |
| 工具结果只有 results/trace，模型仅看到正文和来源 | 新增 sources 元数据数组；模型可见同步状态、缺失标识符、分数类型和结构化 citation，截断会明确提示 |
| 宿主自行编写文索线程适配 | 从 plugins.general.context.knowledge.host 导入 WenSuoKnowledgeIndex(factory, max_pending=8)，工厂在工作线程创建新 KnowledgeBase，通过 knowledge.index 挂载 |
| 搜索后需自行处理原文读取 | 文索适配器新增 read_document(document_id, *, expected_sha256, section=None, offset=0, max_chars=20000)；可阅读的挂载索引自动提供 knowledge_read 工具，复用既有 knowledge_read 能力 |
| 模型看到完整同步诊断与每项分数 | 默认突出文档标题、正文和引用，只显示精简同步状态；完整状态仍在 sources 中，include_trace 启用时展示分数 |

安装可选 knowledge extra（axc-wensuo>=0.3.0,<0.4），依赖由 PyPI 正式发行包提供，无需本地文索源码。开发本项目时在仓库根目录执行 `python -m pip install -e '.[knowledge]'`；原先使用文索 editable 安装的环境先卸载 axc-wensuo，再执行该命令，避免继续导入本地源码。没有文索依赖的普通引擎导入仍可用。

适配器固定严格同步、不写 gaps、按当前过滤范围检查缺失标识符。请求候选数传给文索；namespace/source/source_prefix 分别映射 scope/doc_id/path_prefix。非空任意 metadata 和 ACL 条件明确报错，不偷偷转换成标签。资料授权、目录、文索模型配置均归宿主；模板不要同时为同一资料配置 sources。

Host 不接管挂载适配器。先关闭 Host，再 await index.aclose()；已提交查询的取消不代表后台计算已停止，资源关闭会等待收尾并上报后台失败。资源关闭失败可在原事件循环重试 aclose。

原文阅读沿用同一资源与队列，不新增挂载项。expected_sha256 必须来自搜索引用；内容变化抛出文索运行错误，应重新检索再读。分页 offset 是所选全文或章节内的字符偏移，每次最多 20000 字符。阅读不触发目录同步；首次查询负责索引，阅读核对当前原文件。搜索过滤器只约束检索，不能作为阅读授权；宿主仍须限定资源可访问目录。合并分块可能跨章节，默认读全文，不把 heading_path 自动当作整个命中的阅读范围。

已有文索旧协议索引需停止查询并关闭全部旧实例，再由宿主调用 KnowledgeBase.rebuild(root, config=...)。此操作清空派生索引、缓存、失败记录和 gaps，不回滚至旧索引；需要保留的 gaps 先导出。引擎不会自动重建或删除目录。完整契约及示例见[知识库插件](../axc_agent_engine/plugins/general/context/knowledge/README.zh-CN.md#文索持久化目录后端)。

## 插件分类目录迁移

本次将 28 个插件从扁平目录迁至职责分类；不保留旧扁平包或导入兼容别名。下表路径均相对于 `axc_agent_engine/`，Python 模块路径将 `/` 替换为 `.`。主门面 `axc_agent_engine.host` 的名称、签名、返回、异常及运行行为不变；manifest 包/入口/服务 ID、YAML 插件键和服务依赖也不变。

分类目录不是插件，可以任意嵌套；开发检查按清单递归定位，运行时保持显式注册。分类本身不加载子插件，不因目录规划新增媒体或视频功能。旧代码若只使用主门面无需换导入；直接引用下列插件包的宿主/插件开发代码须更新到新路径。

| 旧扁平目录 | 当前插件目录 |
| --- | --- |
| `plugins/agent_runtime/` | `plugins/runtime/agent_runtime/` |
| `plugins/model_runtime/` | `plugins/runtime/model_runtime/` |
| `plugins/tool_runtime/` | `plugins/runtime/tool_runtime/` |
| `plugins/session_runtime/` | `plugins/runtime/session_runtime/` |
| `plugins/workflow_runtime/` | `plugins/runtime/workflow_runtime/` |
| `plugins/task_runtime/` | `plugins/runtime/task_runtime/` |
| `plugins/react/` | `plugins/general/reasoning/react/` |
| `plugins/por/` | `plugins/general/reasoning/por/` |
| `plugins/reflexion/` | `plugins/general/reasoning/reflexion/` |
| `plugins/compress/` | `plugins/general/context/compress/` |
| `plugins/memory/` | `plugins/general/context/memory/` |
| `plugins/knowledge/` | `plugins/general/context/knowledge/` |
| `plugins/graph/` | `plugins/general/context/graph/` |
| `plugins/builtin_tools/` | `plugins/general/integration/builtin_tools/` |
| `plugins/mcp/` | `plugins/general/integration/mcp/` |
| `plugins/skill/` | `plugins/general/integration/skill/` |
| `plugins/hooks/` | `plugins/general/integration/hooks/` |
| `plugins/collaboration/` | `plugins/general/coordination/collaboration/` |
| `plugins/swarm/` | `plugins/general/coordination/swarm/` |
| `plugins/sessions/` | `plugins/general/coordination/sessions/` |
| `plugins/human_in_the_loop/` | `plugins/general/governance/human_in_the_loop/` |
| `plugins/risk_guard/` | `plugins/general/governance/risk_guard/` |
| `plugins/safety/` | `plugins/general/governance/safety/` |
| `plugins/repetition_guard/` | `plugins/general/governance/repetition_guard/` |
| `plugins/output_format/` | `plugins/general/output/output_format/` |
| `plugins/post_process/` | `plugins/general/output/post_process/` |
| `plugins/tracing/` | `plugins/general/observability/tracing/` |
| `plugins/cost_statistics/` | `plugins/general/observability/cost_statistics/` |

八个插件专属宿主模块的迁移如下，导出符号与调用契约不变。其余插件的日常宿主入口仍为主门面，不新增重复出口。

| 旧宿主模块 | 当前宿主模块 |
| --- | --- |
| `axc_agent_engine.plugins.sessions.host` | `axc_agent_engine.plugins.general.coordination.sessions.host` |
| `axc_agent_engine.plugins.graph.host` | `axc_agent_engine.plugins.general.context.graph.host` |
| `axc_agent_engine.plugins.knowledge.host` | `axc_agent_engine.plugins.general.context.knowledge.host` |
| `axc_agent_engine.plugins.mcp.host` | `axc_agent_engine.plugins.general.integration.mcp.host` |
| `axc_agent_engine.plugins.skill.host` | `axc_agent_engine.plugins.general.integration.skill.host` |
| `axc_agent_engine.plugins.compress.host` | `axc_agent_engine.plugins.general.context.compress.host` |
| `axc_agent_engine.plugins.tracing.host` | `axc_agent_engine.plugins.general.observability.tracing.host` |
| `axc_agent_engine.plugins.output_format.host` | `axc_agent_engine.plugins.general.output.output_format.host` |

下面历史迁移表保留当时的旧来源列，目标列指向最终现行位置；不能把历史旧路径当成仍受支持的入口。

## 插件宿主入口与 sidecar 冻结补充

4.0.0 使用分类后的插件路径。主门面的注册类和共享资源保持原入口；插件专属能力唯一从 `plugins.<分类路径>.<插件目录>.host` 导入。原 sessions.protocol/notices、graph.config/service/support、knowledge/mcp/memory.support 及 commands.workspace 模块已删除，不留兼容 shim。sidecar 和其余仍在使用的深层模块保留为实现，其路径不属于宿主公开契约，不作为兼容入口维护。以下路径均相对于 `axc_agent_engine`。

| 旧导入路径 | 新公开路径 |
| --- | --- |
| `plugins.sessions.protocol.SessionService` / `SessionInfo` / `SessionMessage` / `SessionCaller` | `plugins.general.coordination.sessions.host` 的同名类型 |
| `plugins.sessions.notices.notice_id`（以及插件包根导出） | `plugins.general.coordination.sessions.host.build_notice_id` |
| `plugins.sessions.notices.format_notice`（以及插件包根导出） | `plugins.general.coordination.sessions.host.format_completion_notice` |
| `plugins.sessions.notices.decide`（以及插件包根导出） | `plugins.general.coordination.sessions.host.decide_notice_delivery` |
| `plugins.sessions.notices.CALLER_STATES` / `NOTICE_STATUSES` | `plugins.general.coordination.sessions.host` 的同名常量 |
| `plugins.graph.config.GraphConfig` | `plugins.general.context.graph.host.GraphConfig` |
| `plugins.graph.service.GraphService` / `GraphWriteRejected` | `plugins.general.context.graph.host` 的同名类型 |
| `plugins.graph.support.GraphStore` / `GraphSearchResult` / `InMemoryGraphStore` | `plugins.general.context.graph.host` 的同名类型 |
| `plugins.knowledge.support.chunker.Chunk` / `SemanticChunker` | `plugins.general.context.knowledge.host`；已移除类型按本文“知识库两种模式与资源收拢”迁移 |
| `plugins.knowledge.support.ingestion` 的 SourceDocument、IngestionResult、LocalFileIngestionPipeline、DocumentParser、TextDocumentParser、PdfDocumentParser | `plugins.general.context.knowledge.host`；已移除类型按本文“知识库两种模式与资源收拢”迁移 |
| `plugins.knowledge.support.retrieval` 的 EmbeddingClient、HashEmbeddingClient、InMemoryKnowledgeIndexStore、KnowledgeDocument、KnowledgeFilter、KnowledgeIndexStore、KnowledgeSearchRequest、KnowledgeSearchResponse、QueryRewriter、Reranker、RetrievalResult、RetrievalTrace | `plugins.general.context.knowledge.host`；已移除类型按本文“知识库两种模式与资源收拢”迁移 |
| `plugins.mcp.support.connection.MCPConnection`（或 support 包导出） | `plugins.general.integration.mcp.host.MCPConnection` |
| `plugins.mcp.support.models.MCPTool` / `MCPApplicationError` / `MCPTransportError` | `plugins.general.integration.mcp.host` 的同名类型；配置输入新增 `MCPConnectionConfig` |
| 未声明类型的 `skill.catalog` 注入对象 | 实现 `plugins.general.integration.skill.host.SkillCatalog`，返回 `SkillDefinition` 列表；仍挂载原资源名 |
| `plugins.compress.context.boundary` 的 CompressionBoundary、CompressionBoundaryStore、InMemoryCompressionBoundaryStore、KVCompressionBoundaryStore | `plugins.general.context.compress.host` 的同名类型；召回资源契约新增 RecallMatch / RecallResource |
| `tracing.exporter` 未声明的 duck-typed 回调 | `plugins.general.observability.tracing.host.TraceExporter`，继续挂载同名资源，支持同步/异步导出 |
| `plugins.output_format.plugin.OutputContractError` | `plugins.general.output.output_format.host.OutputContractError` |
| `adapters.commands.workspace.WorkspaceCommandExecutor` | `host.WorkspaceCommandExecutor` |
| `extensions.declarations.ToolDeclaration` / `CapabilityDeclaration` / `PluginDeclaration` 用于宿主发现 | `host` 的同名类型；extensions 保留插件作者定义契约，不是兼容 shim |
| `sidecar` 根聚合导入 | 对应 `sidecar.agent_selector` / `cost_optimizer` / `distiller` / `failure_miner` / `orchestration` 应用包导入 |
| `sidecar.agent_selector.core` / `cost_optimizer.core` / `distiller.core` / `failure_miner.core` / `orchestration.service` 中公开类型或函数 | 分别从 `sidecar.agent_selector` / `cost_optimizer` / `distiller` / `failure_miner` / `orchestration` 应用包导入同名项 |
| `sidecar.eval.judge.LLMJudge`；matcher 的 AnnotationMatch/AnnotationMatcher；runner 的 EvalCase/EvalDataset/EvalResult/EvalRunContext/EvalRunner/CaseOptionsFactory；report 的 EvalReport/generate_report；store 的 EvalStore/AnnotationStore/AnnotationReply/两内存实现 | `sidecar.eval` 的同名项；EmbeddingProvider 也从该包导入 |
| `sidecar.multi_agent.shared_context.SharedContext`、scheduler 的调度协议/实现、stop_condition 的停止协议/实现、session 的会话类型 | `sidecar.multi_agent` 中对应公开项；注入与事件 DTO 同包，完整名称见应用 README |
| `sidecar.simulation.models` / interfaces / defaults / adapters / action_parser / runner / modes / report 的宿主数据和协议 | `sidecar.simulation` 中对应公开项；内部提示词构造不迁入公开范围 |
| `sidecar.eval.*` / `sidecar.multi_agent.*` / `sidecar.simulation.*` 内部模块中的宿主接口 | 对应应用包 `__init__` 公开的同名接口，逐项名单见 [sidecar](../axc_agent_engine/sidecar/README.md)；不要使用深层实现路径 |

Graph JSONL 每行必须为对象；非对象值统一抛包含来源和行号的 `ValueError`，不再泄漏 TypeError/AttributeError。

GraphStore 实现方还须实现 `find_entity(name, entity_type="concept", aliases=None)`，按与 upsert 相同的同名/别名规则返回实体或 None；新增两个必需的精确计数方法：`entity_count() -> int` / `relation_count() -> int`。GraphService 不再偷偷读取实现的 entities/relations 字典。参考存储删除后新增不会复用仍存活的 ID，避免覆盖实体或关系。服务的关系写入会在新增端点前验证实体类型和容量，拒绝时不遗留端点；满容量允许更新已有实体/关系。`GraphWriteRejected(message, code="graph.write_rejected")` 携带具体拒绝代码。

通知 ID 的两段会话/运行 ID 采用百分号编码，包含 `:` / `%` 的 ID 不再互相碰撞；普通字母数字 ID 结果不变。

工具配置从声明生成：`[tool.name for tool in declaration.tools if tool.loadable]`。builtin_tools 的 tool_search 只会在 defer 非空时自动出现，不能写入 load/defer；出现条件由结构化 `availability` 描述。固定自动工具 loadable=False，动态工具由 dynamic_tools 标明，静态声明不授权调用。

TASK_PROMPT_PREFIX、memory 的 EXTRACT_PROMPT、por 的 OBSERVE_PROMPT 从未作为宿主稳定协议；本次不公开它们，宿主使用主门面的任务/需求记录与插件公开资源。内部提示词可以随实现调整。memory 的内部抽取服务、BM25 等知识策略和 MCP 传输生命周期实现均不公开。

冻结前同时修正真实失败流程：

- builtin_tools 实际注册 load（空时默认集）与 defer 的并集；只配置 defer 的工具现在能在搜索激活后执行，不再先宣称激活、后报未知工具。调用后再次隐藏，宿主仍须提供执行资源。
- tracing 关闭不再提前清空在途导出：等待全部已启动工作，普通单错误原样传播，多错误或供应方取消以 BaseExceptionGroup 保留；关闭等待取消/期限到达时仍跟踪未完成导出供重试。已报告错误不会重复上报，成功重试不重复执行已完成写入；外部导出对象仍归宿主所有。

- `PdfDocumentParser.parse` 缺 PyMuPDF 时从静默 None 改为 `RuntimeError`（保留 ImportError cause）；显式文件没有解析器时，`ingest` 的 errors 记录失败。显式 `parsers=[]` 不再自动补默认解析器；插件初始化仍会拒绝有导入错误的资料集。
- `LLMJudge` 供应方错误原样传播；无法解析、非有限或越界评分抛 `ValueError`，不再返回默认 0 / 0.5 或钳位评分。
- `AnnotationMatcher` 嵌入供应方错误原样传播，向量数量与输入不一致抛 `ValueError`，不再悄悄转词法匹配。未配置嵌入供应方时显式选择的词法算法保持不变。
- `LLMSimulationReportGenerator(None)` 抛 `ValueError`；模型错误原样传播，坏 JSON 抛 `JSONDecodeError`、字段结构错误抛 `TypeError`，不再返回旧摘要充当生成成功。生成报告失败不会产生 DONE，但已执行步骤的副作用不撤销。
- `sidecar.simulation.build_action_prompt` 不再作为公开导出；提示词构造属于内部实现。新公开注入协议和 DTO 的完整列表见 [覆盖清单](API_COVERAGE.md#插件对宿主开放的能力)。

## 冻结前开发版的最后一次迁移

| 旧写法 | 冻结后的写法 / 行为 |
| --- | --- |
| `agent.stream_resume(...)` | `agent.stream_resume_run(...)`；原方法删除，没有别名 |
| 已配置检查点存储但运行不存在时返回错误事件 / `ProviderError` | `resume_run` 和 `stream_resume_run` 均直接抛 `NotFoundError`，保留缺失运行 ID；不会调用模型 |
| `requirements.create_revision(...)` | `requirements.create(...)`；参数、返回值和持久化语义不变 |
| `requirements.revise_revision(..., expected_revision=n)` | `requirements.revise(..., expected_revision=n)`；查询仍为 `get_latest` / `get_revision` |
| `HostServices(kernel=parent)` | 插件开发层 `with runtime_scope(parent) as child:`，通过 `child.require(AGENT_HOST_FACTORY)(kernel=child, ...)` 创建 Host；普通宿主继续使用 `create_host(...)` |
| `HostServices(workflow_runtime_factory=factory)` | 插件开发层挂载 `workflow_runtime_plugin(factory)`，由 `WORKFLOW_FACTORY` 服务注入 Agent；见[完整装配示例](PLUGIN_DEVELOPMENT.md) |
| 依赖 Burr 自身的默认遥测开关 | 引擎使用 Burr 默认关闭遥测；仅显式 `BurrWorkflowRuntime(telemetry_enabled=True)` 开启，详见[安全政策](SECURITY.md) |

`session_id=None` 每次独立执行，不加载或保存命名会话，也不自动生成会话 ID。要连续对话，显式复用同一个非空 ID；运行检查点与命名会话是两套记录，匿名运行仍可能保存检查点。

## 使用者入口与装配

| 旧写法 | 新写法 / 新行为 |
| --- | --- |
| `from axc_agent_engine import Engine`、`engine.Engine(...)` | `from axc_agent_engine.host import create_host, Host`；`host = create_host(...)` |
| `bundles.default.create_agent_host` | `host.create_host`；文档和变量统一称 Host |
| `AgentHost`、`AgentHostPort` | 使用者类型 `Host` |
| `AgentPort`、`AgentTemplatePort` | 使用者类型 `Agent`、`AgentTemplate` |
| 从根包导入 Agent、模型、事件、存储等 | 日常使用全部从 `axc_agent_engine.host` 导入；根包保留插件内核构件 |
| `HostServices(storage=HostStorage(...), execution=ExecutionPorts(...))` | `HostServices(message_store=..., checkpoint_store=..., kv_store=..., artifact_store=..., audit_sink=..., command_executor=...)`，字段直接表示注入对象 |
| 给宿主传 `ExecutionServices`，包括内部 run control / scope | 使用者不能构造这些内部生命周期字段；插件开发层自行使用执行契约 |
| `Engine(task_resources=...)`、`engine.tasks` 的隐式能力 | 显式挂载 `task_runtime_plugin(TaskResources(...))`，然后用有类型的 `host.tasks` |
| `host.plugin_registry` | 普通 Host 不公开此属性；保存并使用创建时传入的 `PluginRegistry` |
| `host.capabilities.require(TASKS)` | `host.tasks`；未挂载时抛出明确的服务缺失异常并指出插件 |
| 缺失/不可读模板或提示词文件混用配置错误 | 缺失 `NotFoundError`；目录/非法路径 `InvalidArgumentError`；编码错误 `ConfigError`；读取 IO 故障 `HostActionRequiredError` 保留路径/cause |
| `Engine.close(timeout=...)` | `await host.close()`；删除 timeout 参数，不接受旧签名；共享关闭任务，清理失败保留重试 |
| 同步 `template.instantiate(...)` / `instantiate_async(...)` | 仅 `await template.instantiate(...)`，失败返回前等待可完成的回滚 |
| 每个示例自行选择基础模型/工具/会话实现 | `create_host` 显式选择官方基础组合；自定义插件装配见插件开发指南 |

## Agent 方法与参数

| 旧写法 | 新写法 / 新行为 |
| --- | --- |
| `agent.chat(text, ...)` | `await agent.run(text, *, session_id=None, options=None)`，成功返回 `str` |
| `agent.chat_with_messages(list_of_dicts, ...)` | `await agent.run(list_of_LLMMessage, ...)`；输入统一为文本或有类型消息 |
| `agent.stream(text, ...)` / `stream_with_messages(...)` | `agent.stream_run(input, *, session_id=None, options=None)`，异步迭代 `Event` |
| `agent.resume(run_id, message=...)` | `await agent.resume_run(run_id, input=None, *, options=None)` |
| `agent.resume_stream(run_id, message=...)` | `agent.stream_resume_run(run_id, input=None, *, options=None)` |
| 独立 `llm_options={...}`、`run_options={...}`、`metadata={...}` | `options=RunOptions(model_options=..., metadata=..., run_id=..., ...)` |
| 匿名会话 `session_id=""` | `session_id=None`；明确指定会话时 ID 不为空 |
| 在 metadata 中伪装 run ID | `RunOptions(run_id="...")`，ID 属于运行控制参数 |
| `host.get_agent(name)` 找不到返回 `None` | `get_agent` 返回 `Agent` 或抛不存在异常；只有 `find_agent` 返回 `Agent \| None` |
| `agent.get_session(id)` 找不到返回 `None` | `get_session` 返回 `Session` 或抛不存在异常；只有 `find_session` 返回 `Session \| None` |
| `host.cancel_run(id, reason="cancelled") -> bool` | `host.cancel_run(id, *, reason) -> RunCancellation`；reason 必填，运行不存在时报错 |
| `agent.send_message(...) -> str` | 返回 `SendMessageStatus` 枚举；每个枚举的处理见 SDK |
| `agent.reset_session()` / `reset_session("")` | `reset_session(session_id)` 只重置一个；`clear_sessions()` 明确清空本 Agent 会话 |
| `agent.can_rewind(session_id, before_run_id)` | `agent.can_rewind(session_id, *, before_run_id)`，与 `rewind_session` 一致 |
| `host.get_compaction_state(agent_name, session_id)` | `agent.get_compaction_state(session_id)`；需要试探时 `find_compaction_state` |
| `host.compact_session(agent_name, session_id)` | `await agent.compact_session(session_id)` |
| `agent.call_host_operation("compact_session", ...)` | 使用对应具名方法；字符串选择器不属于宿主 API |
| `agent.registry` | `agent.tools`，与宿主保留的 `PluginRegistry` 插件类注册职责分开 |
| `agent.inspect() -> dict` | 返回 `AgentDescription`，字段有类型，不再按猜测键读取 |
| `agent.discard_fork(failure)` | `await agent.discard_fork(branch_run_id, *, branch_session_id)`，使用分支标识 |
| `channel.reply(request_id, reply_dict)` | `channel.reply_to_request(request_id, *, reply=ApprovalReply(...) / QuestionReply(...))`；回复校验抛 `InvalidArgumentError` |
| `agent.check_shutdown()` / `stop_admission()` | 内部生命周期，不在使用者类型上；宿主使用 `close`、`cancel_run`、`unload_agent` |

`fork_run` 仍返回独立分支的 `ForkedRun`。失败时保留可清理的分支标识，宿主恢复存储后显式调用 `discard_fork`。这不是源会话回滚，也不会删除源运行。恢复、分叉和回退都核对原所有者，不能给无归属快照临时附加一个新身份。

## 任务与需求

| 旧写法 | 新写法 / 新行为 |
| --- | --- |
| 直接 import `task_runtime/domain/TaskRuntime` / 自行构造内部执行器 | 从 `host` 导入公开任务类型，通过 `host.tasks` 使用已装配能力 |
| `tasks.submit(contract, key)` / `submit_many(submissions)` | `submit_task` / `submit_tasks`；提交持久契约，批量提交原子校验 |
| `tasks.execute(id)` / `execute_many(ids)` | `execute_task` / `execute_tasks`；实际执行并独立验收 |
| `tasks.get(id)` | `get_task(id)`，缺失抛异常；显式试探用 `find_task(id)` |
| `tasks.events(id, after=...)` | `get_task_events(id, *, after_sequence=0)`；游标是序号，不是任务 ID |
| `tasks.wait(id, timeout_seconds=60)` | `wait_task(id, *, timeout_seconds=None)`；None 明确表示不超时，仅自身期限到达抛 TaskWaitTimeoutError、不取消后台；自定义工具/验收器 TimeoutError 原样传播 |
| `tasks.cancel(id, version, reason)` | `cancel_task(id, *, expected_version=version, reason=reason)` |
| `tasks.resolve(id, version, "safe_to_retry")` | `reconcile_effects(id, *, expected_version=version, resolution=EffectResolution.SAFE_TO_RETRY)` |
| 字符串 `"stop_with_known_effects"` | `EffectResolution.STOP_WITH_KNOWN_EFFECTS` |
| `tasks.recover()` / `serve(...)` | `recover_tasks()` / `run_workers(*, poll_interval_seconds=0.1)` |
| `tasks.release_workspace(task_id, attempt_id)` | `release_workspace(task_id, *, attempt_id)` |
| `requirements.create(...)` / `revise(..., version)` | `create(...)` / `revise(..., *, expected_revision=...)` |
| `requirements.get(id, revision=None)` | `get_latest(id)`；指定版使用 `get_revision(id, *, revision=...)` |
| 内部 `check_requirements` 才能判断需求是否过期 | 公开 `tasks.check_requirements(task_id) -> RequirementCheck`，只读返回引用版和最新版 |
| 私有规范 JSON 工具 | `from axc_agent_engine.host import canonical_json, result_hash` |
| 预先手动 `validate_submission` / `validate_resources` 再提交 | `submit_task(s)` 是校验并提交的公开原子边界；不要自己拼内部步骤 |
| `agent_call` / `swarm_dispatch` / 临时任务调度器 | 契约化 `delegate_task` / `delegate_tasks`；提交 `TaskContract` 并使用持久任务服务 |
| 解析最终文本或 `metadata.task_result` 作为交付 | 模型通过 `submit_task_result` 提交候选；宿主验收器决定是否 accepted |
| 无 description/schema 的自定义验收器 | `VerifierRegistry.register_verifier(..., description=..., rule_schema=...)`，非法规则在任务提交前失败 |
| 无版本、无来源的产物引用 | 任务 `ArtifactRef` 必含 `protocol_version=1`、scope、内容哈希、大小、媒体类型及生产任务/尝试 |
| 将普通检查点“工具已返回”当作任务效果结算 | 任务使用自己的效果日志；未知写入必须核对，不通过重放猜测结果 |

工作区隔离只保证声明的范围。`contains_effects` 是宿主对命令执行器的保证，不是 cwd 路径带来的权限。任务取消、恢复或失败不能自动撤销外部副作用。`TaskStore` 的读事务不能写入，必须实现状态索引分页和独立只读证据日志；参见 [任务存储契约](TASK_RUNTIME.md)。

## 插件、配置与数据形状

| 旧写法 | 新写法 / 新行为 |
| --- | --- |
| 类级 `name` / `display_name` / `description` / `version` / `depends_on` / `required_services` | 唯一元数据来自必填 `manifest.json`；`services` 只绑定声明接口对应的类型 |
| 散落的 `plugins/builtin/*.py`、`plugins/strategies/*.py` | `plugins/<分类路径>/<插件目录>/`，实际插件目录必须有清单及中英文 README |
| 跨插件 import 另一个插件的私有实现 | 通过声明的服务接口取得实现；公开共享协议放 `extensions` |
| `runtime.routing` | `runtime.strategy`；POR 模式放 `plugins.por.mode` |
| 把供应方 `model` 写成方法或非字符串并依赖自动转换 | `LLMProvider.model` 必须为字符串属性；不调用旧方法、不吞元数据读取异常 |
| `AgentInfo.routing_mode` | `AgentInfo.strategy` |
| `BasePlugin.transform_messages` 同步实现 | 必须 `async def`；不创建嵌套事件循环 |
| `ToolDefinition.display_name` 可空 | 注册时必须是非空显示名称 |
| `ToolDeclaration` 没有模型说明 | 必填 keyword-only `description`；界面显示名不能替代模型说明 |
| factory 注册靠构造实例发现元数据 | `register_factory(..., plugin_cls=...)`；查询声明/配置不实例化插件 |
| 用 `**kwargs` 或参数字典维持旧宽签名 | 使用明确 typed 配置；旧未知字段直接失败 |
| `config_field` / `object_field` / `array_field` | 直接 `PluginConfigField(...)`，明确 children / item_schema / default |
| 装饰器散落的 timeout/read-only/deferred 参数 | `@tool(..., options=ToolOptions(...))` |
| `put_*` 散落的 run_id/durable/expires_at | `lifetime=ArtifactLifetime(...)` |
| `ToolOutput.context_view(max_chars=...)` 等截断参数 | 无截断参数；大结果完整写入 ArtifactStore，再显式分页 |
| `durable_tools.max_chars` | 删除；保留明确协议预算，不做隐式字符裁剪 |
| 辅助模型直接 `.ask` 丢弃 usage | 插件使用公开辅助模型调用契约；独立调用显式绑定模型服务作用域 |
| recall 任意字符串/别名/数字字符串 | 明确 text/数值 score/metadata 结构；外部空结果保持空，不降级本地历史 |
| `run_skill_script` 未注入命令执行器时自动创建本地进程执行器 | 宿主显式注入 `HostServices(command_executor=...)`；缺失抛 `MissingServiceError`，插件不自行选择执行环境 |
| `if resource` 选择默认资源 | 只有 `None` 表示未提供，假值宿主对象也保留身份 |
| 内部直接实例化行为列表且发布作用域服务 | 服务提供型行为插件经注册表初始化，生命周期由 Kernel 统一持有 |

## 3.3.2 根包导出的归属

以下列出 `596bfc8` 根包 `__all__` 的全部用途；不是保留旧导入的别名表。

| 旧根包符号 | 新归属 |
| --- | --- |
| `Engine`、`Agent`、`AgentModels`、`AgentTemplate` | `host.create_host`、`host.Host`、`host.Agent`、`host.AgentModels`、`host.AgentTemplate` |
| `Event`、`EventType`、`LLMConfig`、`LLMMessage`、`LLMResponse`、`LLMStreamChunk`、`LLMUsage` | 宿主门面 `host` 中同名公开类型 |
| `PluginRegistry` | 宿主门面中同名类型 |
| `Capability`、`ToolDefinition`、`ToolOutput` | 插件开发层 `extensions.capabilities`、`extensions.schema`、`extensions.tool_output`，不在宿主门面 |
| 通用 `ArtifactRef` | 改名 `ToolArtifactRef`；任务证据 `ArtifactRef` 是另一个有完整来源的协议 |
| `ArtifactStore`、`InMemoryArtifactStore` | 宿主门面中同名存储接口与实现 |
| `AuditEvent`、`AuditEventType`、`InMemoryAuditSink` | 宿主门面的审计类型 |
| `Checkpoint`、`CheckpointStatus`、`CheckpointStore`、`InMemoryCheckpointStore` | 宿主门面的检查点类型 |
| `ForkCleanupResult`、`ForkedRun`、`ForkFailure`、`fork_failure_of`、`RewindResult` | 宿主分支/回退契约；清理调用改为显式分支标识，见 SDK |
| `ConcurrencyConfig` | 宿主门面配置 |
| `ExecutionLimiter`、`RateLimiter`、`SessionExecutionGate` | 内部并发实现；宿主配置并发限制，不直接操纵执行位 |
| `InputProvider`、`InputProviderResult` | 宿主门面的输入协议；默认原样输入无需创建适配器 |
| `PassthroughInputProvider` | 默认输入处理属于内部实现，不再要求宿主创建 |
| `PolicyDecision`、`PolicyEvaluator`、`PolicyRequest` | 宿主门面的权限协议 |
| `CapabilityPolicyEvaluator` | `extensions.policy` 中的公开参考实现；宿主用 allowed_capabilities 或注入 PolicyEvaluator |
| `ResourceRegistry` | 插件开发层 `extensions.resources`；普通宿主通过 `create_host(resources=...)`、模板 mounts 注入对象 |
| `ResourceError`、`DuplicateResourceError`、`ResourceNotFoundError`、`ResourceTypeError` | 宿主门面的公开异常；缺失或冲突直接报错 |
| `ErrorCategory`、`ErrorEnvelope` | 公开错误数据；方法异常分类见 SDK |
| `BasePlugin`、`tool` | 插件开发层 `extensions.base`、`plugin_support.tool_decorator`；普通宿主不需要导入实现基类 |
| `__version__` | 根包版本查询仍保留 |

## 注册表、资源和默认值

| 旧写法 | 新写法 / 新行为 |
| --- | --- |
| `PluginRegistry.register` / `register_many` | `register_plugin` / `register_plugins` |
| `PluginRegistry.create` / `get` / `names` | `create_plugin` / `get_factory` / `list_plugin_ids`；缺失严格报错，试探用 `find_factory` |
| `AVAILABLE_BUILTIN_PLUGINS` | `BUILTIN_PLUGINS`，显式选择后注册；不是自动加载 |
| `VerifierRegistry.register` / `require` | `register_verifier` / `get_verifier` |
| `ConcurrencyConfig(max_engine_concurrent_runs=0, queue_timeout=0)` | `ConcurrencyConfig(max_concurrent_runs=None, queue_timeout=None)`；None 分别不限并发、无限等候；正数才是实际限额 |
| `LLMConfig` / `RateLimitedProvider` 用 0 表示无并发/RPM/排队限制 | 对应字段使用 `None`；0、负数、布尔和非有限数不是“未提供” |
| `CommandSpec.command/cwd=""`、timeout=0；`CommandResult.*_path=""` | 可选字段用 None；timeout 默认 60 秒，None 不限时，0 非法；argv 与 shell command 二选一 |
| `TaskResources.worker_id=""` | `worker_id=None` 表示生成新 UUID；明确 ID 必须有效 |
| `TaskResources.run_options` 返回 dict | `TaskRunOptionsFactory` 返回 `RunOptions`，不能覆盖任务 run ID |
| `ConfigValueError` | 合并到 `ConfigError` |
| `CancelledError` / `TimeoutError` 引擎别名 | `ExecutionCancelledError` / `ExecutionTimeoutError`；与 asyncio 控制流异常分开 |
| `SQLiteTaskStore(":memory:")`、空路径或裸 sqlite3.Error | 路径非法抛 `InvalidArgumentError`；SQLite 初始化/访问故障抛 `HostActionRequiredError`，保留路径/cause，修复后可重试 |
| `KVStore.get/set/delete` | `get_value/find_value/set_value/delete_value`；严格 get 缺失抛异常 |
| `KVStore.list_keys(prefix="")` / `InMemoryKVStore(ttl=0)` | `list_keys(prefix=None)` / `InMemoryKVStore(ttl_seconds=None)`；None 不限前缀、不过期 |
| `CheckpointStore.save/latest/list` | `save_checkpoint/find_latest_checkpoint/list_checkpoints`；新增严格 `get_latest_checkpoint` |
| `CheckpointStore.list_runs(status="",kind="")` | keyword-only `status:CheckpointStatus\|None=None, kind:str\|None=None` |
| `InMemoryCheckpointStore` 容量 0 / `.stats()` 字典 | 容量用 None 表示无限；`get_stats()->CheckpointStoreStats` |
| `Checkpoint(status="completed")` / 省略 run_id | 必填 run_id，status 传 `CheckpointStatus.COMPLETED`；JSON 恢复用 `Checkpoint.from_dict(CheckpointData)` |
| `ArtifactStore.put_text/put_bytes/put_file_ref` | `write_text/write_bytes/register_file`；注册文件引用不转移文件所有权 |
| `ArtifactStore.read/read_page/search/stat` | `read_artifact/read_artifact_page/search_artifact/get_artifact`；试探用 `find_artifact` |
| `ArtifactStore.delete/delete_run/gc/stats` | `delete_artifact/delete_run_artifacts/collect_garbage/get_stats`；清理与统计返回有类型结果 |
| `InMemoryArtifactStore` 容量或 TTL 为 0 | 对应 max_entries/max_bytes/default_ttl_seconds 使用 None；非法值失败，不修正 |
| `InMemoryMessageBus(max_idle_rounds=...)` | `idle_timeout_seconds:float\|None=None`；单位秒，None 不因空闲终止 |
| `VectorStore.search` 返回任意 dict | `list[VectorSearchMatch]`，字段 id/text/score/metadata 明确 |
| `InMemoryAuditSink.list_events(event_type="")` | `event_type=None` 表示全部；事件类型允许插件自定义字符串 |
| 任意任务记录校验抛 Pydantic ValidationError | 公开构造/JSON/更新校验抛 `InvalidTaskError`，原异常保留为 cause |

## 会话历史与检查点来源

会话持久历史不再包含模板 system prompt；宿主无需手工把它加入会话。输入 `LLMMessage(role="system")` 和 `developer` 指令会独立保留。重新加载模板后，下一次新运行使用新模板指令；续跑或分叉仍使用原执行的上下文。

执行检查点 `state.system_prompt: str` 现在必填，包括空模板指令 `""`。它记录该次执行的模板指令来源，使续跑、分叉写回会话时可以剥离宿主指令并保留输入指令。续跑、分叉或回退遇到缺失或类型错误均抛 `StateConflictError`，`can_rewind` 对这类非法记录返回 `False`；旧检查点必须由宿主根据真实原配置显式迁移，没有推断或兼容默认值。`history_start` 始终是已剥离模板指令的会话历史，rewind 直接恢复它。

会话替换、删除和清空均先提交持久化，再更新缓存。后端故障时原缓存仍可读，异常照常传播。

## 文件路径迁移

| 旧模块前缀 | 新职责位置 |
| --- | --- |
| `engine`、`agent`、`core` 中的执行实现 | `plugins.runtime.agent_runtime`；宿主调用门面，插件仅引用公共 contracts |
| `llm` | `plugins.runtime.model_runtime` 的运行实现；模型客户端在 `adapters.llm`；宿主从门面导入 |
| `tools` | `plugins.runtime.tool_runtime`；`ToolOutput` 等公开数据在 `extensions` |
| `tasks`、`planning` | `plugins.runtime.task_runtime`、`plugins.general.reasoning.por.planning`，domain 是内部实现 |
| `runtime` | 公共数据在 `extensions`，执行实现归各插件，通用纯辅助函数在 `plugin_support` |
| `workflow`、`storage`、`observability` | 工作流运行归插件；宿主适配器在 `adapters`；公共协议在 `extensions` |
| `plugins.base`、`plugins.registry` | 公共基类 `extensions.base`；宿主 `host.PluginRegistry` |

升级检查应实际走创建、加载、运行、失败、关闭和恢复，并核对落盘记录；不能只检查 import 成功。当前公开 API 冻结后，新的公开破坏性变更必须同步更新本指南和 [CHANGELOG](../CHANGELOG.md)。

模板路径参数明确接受 `str | pathlib.Path`；其他类型和空字符串抛 `InvalidArgumentError`。

## HTTP 请求参数

| 旧行为 | 新行为 |
| --- | --- |
| `n=0`、负数被忽略；布尔或数字字符串被转换 | `n` 必须省略、传 null（同省略）或使用正整数；非法类型/非正数在加载 Agent 前返回 422，`n > 1` 仍返回不支持参数的 400 |
| `stream_options.include_usage` 使用真值转换 | 只接受 JSON `true` / `false`；字符串、数字和 null 返回 422 |

## 输出格式校验

`output_format` 始终使用必装的 `jsonschema`；删除手写降级校验、`ValidationResult.degraded` 及校验工具/审计 metadata 中的 `degraded` 字段。非法 schema 在实例初始化时抛 `SchemaError`，不再作为输出错误调用模型修复；未知 `$schema` 方言明确拒绝。校验不读取外部 `$ref`，本地 `$defs` 可用，无法解析的引用抛 `SchemaError`。有效 schema 下的输出修复与严格模式行为保持显式配置。`NaN`、`Infinity`、`-Infinity` 不再作为合法 JSON 数值通过校验，而是解析失败；开启自动修复时须替换为合法 JSON 并重新校验。

修复调用不再把供应方异常存进 `RepairResult.errors` 后返回；供应方 `TimeoutError` 与清理错误原样传播，使用 `validation.errors` 查看正常返回内容的格式问题，序列化 `errors` 也只表示这些校验错误。本插件修复期限到达抛 `ExecutionTimeoutError`，超时后吞取消返回不算修复成功。行为插件关闭同样不接受超时后的成功返回；清理错误保留并允许后续关闭重试。

函数工具的 `function.arguments` 使用同一严格 JSON 词法解析：`NaN`、`Infinity`、`-Infinity` 返回可纠正参数错误，不执行工具；模型可提交新的合法参数。

工具属性声明为布尔 schema 时，`true` 允许该值，`false` 拒绝该值；省略根 `type` 或使用含 `object` 的联合类型，也会执行既有的必填、属性类型与范围规则。没有增加递归属性或其他未声明支持的关键字。合法可调用工具与已注入资源不再因 `__len__` 返回 0 而被当作缺失；只有 `None` 表示未提供。

## 五种循环模式统一选择

4.0.0 按用户授权扩展模式入口及程序执行契约；其余接口继续遵守本版冻结范围。

| 原用法 | 当前用法 |
| --- | --- |
| 选择策略后还需在 plugins 中显式 enabled | `runtime.strategy` 直接启用已注册策略；对应参数可以省略 enabled，显式 false 仍报错 |
| 默认 `create_host()` 注册表为空，然后手工注册 ReAct/POR | 默认注册表已含 `react/por/eo/codeact/ptc`，删除这五个插件的重复注册；需要完全手动装配时传入显式 `PluginRegistry()` |
| EO 只作为任务尝试反馈能力 | 可直接选择 `runtime.strategy: eo`；对话使用独立评估调用，任务仍走原独立验证器和 max_attempts |
| 没有 CodeAct/PTC 模式 | 分别选择 `codeact` / `ptc`，通过 mounts 的 `program.executor` 提供执行器并明确授权 python_exec |

新增主门面导出 `EOPlugin`、`CodeActPlugin`、`PTCPlugin`、`ProgramExecutor`、`ProgramRequest`、`ProgramResult`、`LocalPythonProgramExecutor`。`ProgramRequest` 包含 code/workspace/timeout/max_output_bytes；`ProgramResult` 包含 stdout/stderr/exit_code；执行协议为异步 `run(request, dispatch)`。本地执行器不隔离文件和网络；外部资源所有权不变。

插件开发层新增 `runtime.program_loop_factory` 服务和 `ToolDefinition.orchestrates_tools=False`。只有负责调用子工具的编排工具应设为 true：它自身不占叶子并发槽，子工具仍经过原共享并发上限、权限和回执流程。该字段不授予工具权限，也不改变写入结算或重试规则。

任务宿主增加可选 `WorkspaceHandle.program_executor` 和 `GitWorktreeProvider(..., program_executor_factory=...)`。使用 CodeAct/PTC 执行契约任务时必须提供任务工作区专属程序执行器；仅提供 Agent 的 program.executor 不满足任务隔离要求。旧命令执行器字段保持原语义。开发层 `ExecutionHooks.program_executor(default)` 允许任务权限扩展选择工作区资源，默认保持传入执行器。

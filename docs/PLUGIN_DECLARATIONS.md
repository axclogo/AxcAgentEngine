# 插件声明接口与内置清单

本文是工具、能力、人工交互和宿主操作的接口参考。插件开发方法见[开发指南](PLUGIN_DEVELOPMENT.md)，各插件的配置和资源要求见[插件目录](PLUGINS.md)。

## 公开接口

```python
from axc_agent_engine.host import (
	CapabilityDeclaration,
	ConfigAvailability,
	PluginDeclaration,
	PluginRegistry,
	ResourceAvailability,
	ToolDeclaration,
)
```

接口签名（说明用，不是函数调用）：

```text
DeclarationRisk = Literal["safe", "moderate", "dangerous"]
PluginCategory = Literal["strategy", "resource", "capability"]
ToolInvocation = Literal["agent", "standalone"]
ToolDeclaration(
    name: str, display_name: str, display_name_en: str,
    capability: str = "", risk_level: DeclarationRisk = "safe", produces_file_changes: bool = False,
    *, description: str, parameters: dict, invocation: ToolInvocation,
    availability: ConfigAvailability | ResourceAvailability | None, loadable: bool = False,
)
ConfigAvailability(key: str, value: Any = None, operator: Literal["eq", "ne", "non_empty", "empty"] = "eq")
ResourceAvailability(resource: str, attribute: str = "")
CapabilityDeclaration(name: str, risk_level: DeclarationRisk)
PluginDeclaration(
    name: str, display_name: str, display_name_en: str, description: str, description_en: str,
    tools: tuple[ToolDeclaration, ...], capabilities: tuple[CapabilityDeclaration, ...],
    depends_on: tuple[str, ...], category: PluginCategory,
    required_services: tuple[str, ...] = (), required_resources: tuple[str, ...] = (),
    optional_resources: tuple[str, ...] = (), dynamic_tools: bool = False,
    host_operations: tuple[str, ...] = (), exclusive_host_operations: tuple[str, ...] = (),
)

PluginRegistry.get_plugin_manifest(self, plugin_name: str) -> PluginManifest
PluginRegistry.get_plugin_declaration(self, plugin_name: str, config: dict | None = None) -> PluginDeclaration
PluginRegistry.get_plugin_dependencies(self, plugin_name: str) -> list[str]
PluginRegistry.register_factory(
    self, name: str, factory: Callable[[], BasePlugin], *, plugin_cls: type[BasePlugin] | None = None,
) -> None
```

`category` 是宿主分组和策略选择的唯一类别字段：`strategy` 是执行循环本身，`resource` 必须由宿主为每个 Agent 指定操作的数据或服务，`capability` 的操作对象来自工具参数或 Agent 自己的工作区与记忆。策略插件不声明工具。是否有工具由声明判断，不使用另一份名单。`required_services` 原样来自入口清单 `requires`；`required_resources` 与 `optional_resources` 是插件完整资源契约（CodeAct/PTC 必需 `program.executor`，graph、knowledge、sessions 分别必需 `graph.store`、`knowledge.index`、`sessions.service`）。插件读取未声明资源直接抛 `UndeclaredResourceError`。依赖插件的资源要求用 `get_plugin_dependencies` 枚举后分别查询；类型、可选条件和所有权见各插件 README。不按目录分类推断类别，也不构造插件来查询。

声明类型都是不可变 dataclass，可以通过 `dataclasses.asdict()` 转成可 JSON 序列化的数据。名称、英文名、说明、英文说明、版本和依赖由清单派生；`PluginConfigSchema` 只含 `fields`，不再保存插件名称或用途。插件类只声明 `category`、工具、能力、资源、宿主操作等行为契约。`get_plugin_declaration(name, config)` 按已校验配置生成参数 Schema 和可选资源，不调用工厂、不访问宿主资源。普通函数工厂必须提供 `plugin_cls=`；以插件类作为 factory 时自动使用该类。实际构造发生于 create/load。

`Agent.tools.list_tools()` 返回 `ToolDescription(declaration, plugin_name, capability_allowed, deferred)`；`declaration` 含完整参数、调用方式、能力和风险，`capability_allowed` 对应该 Agent 的授权结果。动态 MCP 工具在发现时生成同结构声明，`invocation="agent"`。

依赖查询包含完整前置闭包、去重且不包含自身；复用加载器的缺失依赖与环检测，并按拓扑、
phase、priority 排序。同阶段同优先级按广度优先依赖发现顺序（`depends_on` 顺序）。
只校验当前插件的依赖闭包。查询目标未注册时抛 `NotFoundError`；已注册目标的依赖缺失或成环时抛 `PluginInitError`。

运行时工具定义由 `ToolDefinition.from_declaration(declaration, ToolExecution(...))` 生成，展示信息不再重复传递。`@tool` 是同一声明路径的便捷入口，生成并携带完整 `ToolDeclaration`；需要能力、风险、调用方式或出现条件时显式传参。显示名不进入 OpenAI 工具 Schema。第三方工具声明要求见[插件开发指南](PLUGIN_DEVELOPMENT.md#配置和静态声明)。

## 模型说明与界面显示名

`ToolDeclaration.description` 是必填的关键字参数，用于模型工具 Schema 的英文协议说明；
`display_name` 与 `display_name_en` 是给人看的中英文界面名称，不进入模型工具 Schema。
`parameters`、`invocation` 和 `availability` 也是必填声明；运行时 `ToolDefinition` 由
`ToolDefinition.from_declaration(declaration, ToolExecution(...))` 生成，插件只提供执行函数和执行策略。
内置固定工具的 `ToolDefinition.description` 从声明取值，不能用 `display_name` 替代。
遗漏 `description` 会在构造声明时抛出 `TypeError`；空字符串、纯空白或非字符串会抛出
`PluginInitError`。注册及加载阶段校验声明，错误声明不能进入执行阶段。
动态 MCP 工具的说明来自服务器；宿主提供的 Agent description 按原样返回。

任务插件负责生成和识别任务协议上下文；调用方通过公开任务契约接入，不手工拼接内部提示前缀。
协议说明与候选 Schema 使用英文，但不规定 Agent
生成内容的语言；用户需求原文、约束、objective、上游结果及产物内容均按原样传递。
`prompt_hash` 是 ContextManifest 中对完整提示 UTF-8 字节的审计哈希，不参与 TaskContract.digest。
提示文本变化会改变 `prompt_hash`；仅改变提示措辞不会改变任务契约的 digest。

## 声明含义

以下列出主门面常用插件的潜在固定工具，配置或可选资源可以隐藏其中一部分；完整官方插件以实时声明和[插件目录](PLUGINS.md)为准。宿主用 `[item.name for item in declaration.tools if item.loadable]` 生成可配置清单，不能把潜在工具表直接复制到 load。
`availability` 是机器可读条件：`ConfigAvailability` 引用配置 schema 中真实存在的键，`ResourceAvailability` 引用已声明资源及其可选能力。注册表拒绝未知键或资源；空条件为 `None`。
builtin_tools 的 17 个实际工具为 loadable=True，tool_search 为 False、invocation=agent，且仅 defer 非空时自动出现。
其他插件的固定工具由插件自动注册，loadable=False；sessions 的 create/send/stop、collaboration 的 agent_list 和 human_in_the_loop 的 ask_human 通过配置条件控制。
`invocation="standalone"` 的工具可由 `Host.call_tool` 直接执行；`invocation="agent"` 必须使用 `Agent.call_tool`，未指定 Agent 直接报错。standalone 插件不得声明硬插件依赖，否则调用直接报错。所有内置插件当前 `depends_on=()`；除 MCP 外均为 `dynamic_tools=False`。collaboration/swarm 的静态参数是通用协议 Schema；验收器等运行期资源会进一步细化实际参数，宿主应以 `Agent.tools` 的实例声明为准。

完整官方插件与类别以 `PluginRegistry.get_plugin_declaration()` 的实时结果和[插件目录](PLUGINS.md)为准；本文后续只展开主门面常用插件的固定工具，媒体、视频与游戏工具见各自插件 README 与声明，不维护第二份分组名单。

能力风险仅为声明信息，授权与界面提示由宿主决定。工具风险与能力风险是两个不同字段，
例如 `memory_delete` 工具为 dangerous 而对应能力为 safe，
`builtin_tools` 中 shell 等工具的 `risk_level` 为 safe，而对应能力明确为 dangerous。
运行时的 RiskGuard 分类还会应用分类规则；宿主应分别使用两类风险数据，不能把 safe 当作自动授权。

## builtin_tools（内置工具）

能力声明：`file_read` → **safe**；`file_write` → **dangerous**；`http_request` → **dangerous**；`pip_install` → **dangerous**；`python_exec` → **dangerous**；`shell` → **dangerous**。

| 工具名 | 中文显示名 | 工具 capability | 工具 risk_level |
| --- | --- | --- | --- |
| `tool_search` | 搜索延迟工具 | 空（无能力门禁） | safe |
| `get_time` | 获取时间 | 空（无能力门禁） | safe |
| `file_read` | 读取文件 | `file_read` | safe |
| `file_list` | 列出目录 | `file_read` | safe |
| `file_grep` | 搜索文件内容 | `file_read` | safe |
| `file_glob` | 匹配文件路径 | `file_read` | safe |
| `file_tree` | 查看目录树 | `file_read` | safe |
| `file_info` | 查看文件信息 | `file_read` | safe |
| `file_write` | 写入文件 | `file_write` | safe |
| `file_append` | 追加文件内容 | `file_write` | safe |
| `file_edit` | 编辑文件 | `file_write` | safe |
| `http_request` | 发送 HTTP 请求 | `http_request` | safe |
| `python_exec` | 执行 Python | `python_exec` | safe |
| `shell` | 执行命令 | `shell` | safe |
| `pip_install` | 安装 Python 包 | `pip_install` | safe |
| `artifact_read` | 读取附件 | 空（无能力门禁） | safe |
| `artifact_search` | 搜索附件 | 空（无能力门禁） | safe |
| `artifact_page` | 分页读取附件 | 空（无能力门禁） | safe |

## collaboration（Agent 协作）

能力声明：`agent_call` → **safe**；`task_reconcile` → **moderate**。

| 工具名 | 中文显示名 | 工具 capability | 工具 risk_level |
| --- | --- | --- | --- |
| `agent_list` | 列出智能体 | `agent_call` | safe |
| `delegate_task` | 委派契约任务 | `agent_call` | moderate |
| `wait_task` | 等待契约任务 | `agent_call` | moderate |
| `inspect_task` | 查询契约任务 | `agent_call` | safe |
| `cancel_task` | 取消契约任务 | `agent_call` | moderate |
| `publish_task_artifact` | 发布任务产物 | `agent_call` | moderate |
| `reconcile_task` | 核对任务写入 | `task_reconcile` | moderate |

`delegate_task.output_schema`（以及批量 `delegate_tasks`）可以使用
`{"$ref": "#/$defs/ArtifactRef"}`，也可以在属性或数组 items 中引用此定义。
引擎把标准定义固定写入契约的 `$defs.ArtifactRef` 后再计算 digest、持久化并传给执行方；
禁止覆盖该保留定义或引用外部 Schema。ArtifactRef 的八个字段全部必填，包括整数 `protocol_version: 1`。
模型直接复制发布工具返回的完整引用，不手写字段、补全 ID 或删除版本字段。

`ToolDefinition.validate_arguments` 是异步回调，可提供无副作用的完整参数与资源校验；校验先于写意图和工具执行，
抛出 ValueError 表示参数错误，不采用校验函数对参数的修改。显式 `CorrectableTaskError` 也作为工具错误返回；
其他领域 TaskError（例如权限或失效租约）仍原样传播。
协作插件把同一个 Pydantic 协议模型用于工具 Schema、调用前校验和执行时解析，
不会把参数拒绝误记为已经开始的写入。已执行且结果未知的写操作必须先核对；上级通过真实只读证据调用 `reconcile_task`，或宿主使用 `resolve`。

`reconcile_task` 不是只读工具，走同一能力门禁及 `human_in_the_loop.pre_tool_call`；其核对记录与状态原子提交，
不创建需另行核对的外部写意图。审批请求的 `reconciliation` 字段（其他工具为 null），包含目标、
持久未知写入、模型结论和已验证只读调用摘要。字段、根任务专用运行和宿主队列入口见
[任务运行时](TASK_RUNTIME.md#模型核对未知写入)。

## compress（上下文治理）

能力声明：无固定能力。

工具声明：无固定工具。

## cost_statistics（成本统计）

能力声明：无固定能力。

| 工具名 | 中文显示名 | 工具 capability | 工具 risk_level |
| --- | --- | --- | --- |
| `cost_statistics` | 查看用量统计 | 空（无能力门禁） | safe |

## graph（知识图谱）

能力声明：`graph_delete` → **dangerous**；`graph_read` → **safe**；`graph_write` → **moderate**。

| 工具名 | 中文显示名 | 工具 capability | 工具 risk_level |
| --- | --- | --- | --- |
| `graph_search` | 搜索知识图谱 | `graph_read` | safe |
| `graph_upsert_entity` | 更新图谱实体 | `graph_write` | moderate |
| `graph_upsert_relation` | 更新图谱关系 | `graph_write` | moderate |
| `graph_get_entity` | 读取图谱实体 | `graph_read` | safe |
| `graph_get_relation` | 读取图谱关系 | `graph_read` | safe |
| `graph_list_entities` | 列出图谱实体 | `graph_read` | safe |
| `graph_delete_entity` | 删除图谱实体 | `graph_delete` | dangerous |
| `graph_list_relations` | 列出图谱关系 | `graph_read` | safe |
| `graph_delete_relation` | 删除图谱关系 | `graph_delete` | dangerous |
| `graph_status` | 查看图谱状态 | `graph_read` | safe |
| `graph_reload_sources` | 重新加载图谱数据源 | `graph_write` | moderate |
| `graph_export` | 导出知识图谱 | `graph_read` | safe |

## hooks（声明式钩子）

能力声明：无固定能力。

工具声明：无固定工具。

## human_in_the_loop（人工审批）

能力声明：`human_approval` → **safe**。

| 工具名 | 中文显示名 | 工具 capability | 工具 risk_level |
| --- | --- | --- | --- |
| `ask_human` | 请求人工确认 | `human_approval` | safe |

### 人工交互自检

`human_in_the_loop.self_check` 按 Agent 配置，默认关闭：

```yaml
plugins:
  human_in_the_loop:
    enabled: true
    self_check:
      enabled: true
      guideline: 本 Agent 的询问准则全文
```

开启时 `guideline` 必须非空，否则配置错误。自检覆盖 Agent 发起的 `ask_human`、工具审批和任务核对审批；人工手动调用及其审批、宿主发起的提示不参与。插件不内置检查条目。

`ask_human` 首次调用不向人发布问题，而返回 `status=self_check_required`、准则和仅本次运行有效的一次性 `self_check_token`。Agent 按准则处理问题后，必须带有效编号重新调用；编号使用一次即失效，重复、跨运行或已失效编号返回 `tool.invalid_self_check_token`；首次不传编号时会生成新编号。只有带有效编号的提交才发布 `question`，回复超时仍返回 `status=skipped`，不视为同意。

审批由宿主决定自动放行还是交给人。自动放行不触发自检。需要人工决定时，宿主在回复中设置 `self_check_required=True`；引擎以可纠正工具结果把准则返回 Agent。Agent 用相同工具与参数重新发起，并在新一轮回复中给出非空说明后，审批请求才带 `explanation` 和 `self_checked=True`。开启自检时，人决定的审批回复只接受已自检请求，否则返回 `tool.self_check_required`。所有回复还须声明 `decision_source="human"` 或 `"strategy"`。

### 人工交互通道

公开入口：`from axc_agent_engine.host import InteractionChannel, InteractionRequestClosedError, RunOptions`。
宿主为每次 Agent 运行创建一个通道，通过 `options=RunOptions(interaction_channel=channel)` 注入；手动调用通过 `ToolCallOptions(interaction_channel=channel)` 注入。
通道只属于一次运行；恢复 checkpoint 时也须创建新通道。同一运行的并行执行步骤共用该通道，
独立任务、尝试和根核对运行使用不同通道。通道不写入 checkpoint，也不从旧运行恢复未答请求。

宿主用 `async for message in channel` 消费唯一的出站流。消息为 `InteractionMessage` TypedDict 联合：

| type | 字段 |
| --- | --- |
| `approval_request` | `request_id`、`tool_name`、完整 `arguments`、`risk_level`、`file_changes`、`reconciliation`、`explanation`、`self_checked` |
| `question` | `request_id`、`question`、`options`（无选项时为空列表） |
| `request_closed` | `request_id`、`reason`：`timeout` / `run_cancelled` / `run_finished` / `self_check_required` |
| `run_closed` | 最后一条消息，仅含 `type`；此后迭代结束，不再有请求或回复通知 |

`file_changes` 沿用文件预览协议；`reconciliation` 沿用可信核对预览，无该内容时分别是 `[]` / `null`。
所有请求 ID 由通道分配，同一运行中的并发提问也以 ID 配对，不按回复顺序匹配。

宿主在**运行所在的事件循环**同步调用（不使用 await）：

```python
from axc_agent_engine.host import ApprovalReply, QuestionReply

channel.reply_to_request(request_id, reply=ApprovalReply(approved=True, decision_source="human"))
channel.reply_to_request(request_id, reply=ApprovalReply(
    approved=False, decision_source="human", reason="需要补充证据"))
channel.reply_to_request(request_id, reply=ApprovalReply(
    approved=False, decision_source="strategy", self_check_required=True))
channel.reply_to_request(request_id, reply=QuestionReply(answer="选择第二项"))
```

审批接受严格布尔 `approved`、可选字符串 `reason`、`decision_source="human" | "strategy"` 和可选布尔 `self_check_required`；提问只接受非空字符串 `answer`。`self_check_required=True` 只对策略回复有效，表示该请求需要 Agent 先完成自检。错类型、错误字段或额外字段抛出 `InvalidArgumentError`，不会消费尚未结束的请求。
不存在、已回复、已超时或已关闭的 ID 抛出 `InteractionRequestClosedError`；宿主可展示“提示已过期”。
有效 `reply_to_request()` 返回即表示回复已接收，不再为同一请求发送 `request_closed`。
同一 ID 最多接受一次回复；迟到回复不会排队、丢弃、重新放回或影响后续请求。

引擎开始消费运行流时绑定通道，并在运行结束、异常或取消时关闭它。
尚未收到回复的请求先逐项发 `request_closed`，最后发 `run_closed`；请求自身超时先发 `timeout`，
不结束仍在执行的运行。关闭或取消单个请求不会取消其他并发请求；运行结束会关闭全部剩余请求。
正常结束及运行错误用 `run_finished`，取消或提前关闭运行流用 `run_cancelled`。
已终结请求不会再次发关闭消息。`channel.closed` 表示生产端已关闭，宿主仍须读完已排队的终结消息。

出站消费者只负责展示/转发消息，不要阻塞等待用户回答；UI 的独立应答入口调用 `reply_to_request()`。
消费到 `run_closed` 并结束迭代后，宿主可释放通道和提示路由，无须查询任务状态或猜测超时。
跨线程宿主须将回复调度到引擎事件循环，不能直接在其他线程调用通道。
尚未开始迭代的 Agent 流不构成一次运行；需要提前停止已启动的流时，宿主须显式关闭流。

`InteractionChannel.request(kind, fields, timeout)`、`bind(run_id)` 和 `close(reason)` 是引擎生产端操作；
宿主正常接入只创建、消费和回复。缺少通道且策略要求审批时明确拒绝：`当前运行环境没有配置人工交互通道`。
未加载审批插件或策略不要求审批时，不会伪造交互请求。

人工交互通过每次运行独立的 `InteractionChannel` 传递请求和结构化回复。
任务运行接入见
[TaskResources.run_options](TASK_RUNTIME.md#宿主审批接入)。

## knowledge（知识库）

能力声明：`knowledge_read` → **safe**。

| 工具名 | 中文显示名 | 工具 capability | 工具 risk_level |
| --- | --- | --- | --- |
| `knowledge_search` | 搜索知识库 | `knowledge_read` | safe |
| `knowledge_read` | 阅读知识原文 | `knowledge_read` | safe |

`knowledge_read` 工具仅在挂载的 `knowledge.index` 提供异步 `read_document` 时注册；使用同名既有能力授权。

## mcp（MCP 工具）

`dynamic_tools=True`。没有固定工具或固定能力。MCP 工具名来自服务端，能力由 `capability` / `tool_overrides` 配置决定，静态空清单不代表无需权限。宿主需读取运行时发现的 ToolDefinition 并结合配置授权；显示名格式为 `MCP 工具：<远端工具名>`。

能力声明：无固定能力。

工具声明：无固定工具。

## webfetch（网页抓取）

能力声明：`webfetch_read` → **moderate**。

| 工具名 | 中文显示名 | 工具 capability | 工具 risk_level |
| --- | --- | --- | --- |
| `webfetch` | 抓取网页 | `webfetch_read` | safe |

`webfetch` 只接受 HTTP/HTTPS GET，支持 `text`、`markdown`、`html` 三种输出；每次重定向都重新执行共享 SSRF
策略。大正文在宿主提供 ArtifactStore 且已激活 `artifact_read` 或 `artifact_page` 时外部化，并返回 `artifact_id`；
否则工具明确失败，不将大正文内联。HTML 转换需要 `webfetch` 可选安装项。

## memory（记忆系统）

能力声明：`memory_delete` → **safe**；`memory_read` → **safe**；`memory_write` → **safe**。

| 工具名 | 中文显示名 | 工具 capability | 工具 risk_level |
| --- | --- | --- | --- |
| `memory_add` | 添加记忆 | `memory_write` | moderate |
| `memory_add_fact` | 添加事实记忆 | `memory_write` | moderate |
| `memory_add_lesson` | 添加经验记忆 | `memory_write` | moderate |
| `memory_search` | 搜索记忆 | `memory_read` | safe |
| `memory_list` | 列出记忆 | `memory_read` | safe |
| `memory_delete` | 删除记忆 | `memory_delete` | dangerous |
| `memory_export` | 导出记忆 | `memory_read` | safe |

## output_format（输出格式）

能力声明：`output_validation` → **safe**。

| 工具名 | 中文显示名 | 工具 capability | 工具 risk_level |
| --- | --- | --- | --- |
| `output_format_validate` | 校验输出格式 | `output_validation` | safe |

## por（POR）

能力声明：无固定能力。

工具声明：无固定工具。

## post_process（执行后处理）

能力声明：无固定能力。

工具声明：无固定工具。

## react（ReAct）

能力声明：无固定能力。

工具声明：无固定工具。

## reflexion（自我反思）

能力声明：无固定能力。

工具声明：无固定工具。

## repetition_guard（重复防护）

能力声明：无固定能力。

工具声明：无固定工具。

## risk_guard（风险分级）

能力声明：无固定能力。

工具声明：无固定工具。

## safety（安全防护）

能力声明：无固定能力。

工具声明：无固定工具。

## sessions（会话操作）

能力声明：`session_operate` → **moderate**；`session_read` → **safe**。

| 工具名 | 中文显示名 | 工具 capability | 工具 risk_level |
| --- | --- | --- | --- |
| `session_list` | 列出会话 | `session_read` | safe |
| `session_read` | 读取会话 | `session_read` | safe |
| `session_send` | 发送会话消息 | `session_operate` | moderate |
| `session_stop` | 停止会话 | `session_operate` | moderate |
| `session_create` | 创建会话 | `session_operate` | moderate |
| `session_watch` | 订阅会话通知 | `session_read` | safe |
| `session_wait` | 等待会话输入 | `session_read` | safe |

## skill（技能系统）

能力声明：`shell` → **dangerous**；`skill_read` → **safe**。

| 工具名 | 中文显示名 | 工具 capability | 工具 risk_level |
| --- | --- | --- | --- |
| `list_skills` | 列出技能 | `skill_read` | safe |
| `load_skill` | 加载技能 | `skill_read` | safe |
| `skill_status` | 查看技能状态 | `skill_read` | safe |
| `reload_skills` | 重新加载技能 | `skill_read` | moderate |
| `run_skill_script` | 执行技能脚本 | `shell` | dangerous |

## swarm（并行调度）

能力声明：`agent_call` → **safe**；`task_reconcile` → **moderate**。

| 工具名 | 中文显示名 | 工具 capability | 工具 risk_level |
| --- | --- | --- | --- |
| `delegate_tasks` | 分派多智能体任务 | `agent_call` | moderate |

## tracing（链路追踪）

能力声明：`trace_read` → **safe**。

| 工具名 | 中文显示名 | 工具 capability | 工具 risk_level |
| --- | --- | --- | --- |
| `trace_status` | 查看追踪状态 | `trace_read` | safe |
| `get_trace` | 读取执行追踪 | `trace_read` | safe |
| `list_traces` | 列出执行追踪 | `trace_read` | safe |


## 文件改动与上下文压缩

### 文件差异

公开类型 `FileChange`（不可变 dataclass，`to_dict()` 返回 JSON 对象）：

```python
from axc_agent_engine.extensions.file_change import FileChange
```

字段签名：

```text
FileChange(
    path: str,                         # 工作目录内的相对路径，使用 /
    operation: Literal["create", "modify", "append"],
    before_sha256: str | None,          # 不存在的文件为 None，空文件仍有哈希
    after_sha256: str,                  # 对完整原始字节计算 SHA-256
    diff: str,                         # unified diff，3 行上下文，a/<path>、b/<path>
    added: int, removed: int,           # 完整差异的行数，不受展示截断影响
    truncated: bool, binary: bool,
)
```

`file_write`、`file_append`、`file_edit` 成功时返回
`ToolOutput.metadata["file_changes"]: list[dict]`，每项为 `FileChange.to_dict()`。
`ToolOutput.to_dict()` 和 `tool_result` 事件保留此元数据；失败时不提供成功差异。
覆盖已有文件、替换文本为 `modify`；向已有文件追加为 `append`；写入或追加创建文件为 `create`。
编辑不存在的文件明确失败。二进制（包含 NUL 或无法严格解码为 UTF-8）的变更 `binary=True`、
`diff=""`、`added=removed=0`，仍提供完整哈希。`file_edit` 不支持对无法解码的文件替换文本。

插件配置 `builtin_tools.diff_max_bytes` 是正整数，默认 **204800 字节（200 KiB）**。
截断只保留 diff 的 UTF-8 前缀，不切开字符；哈希和行数仍对应完整文件。文件路径必须在配置的工作目录内。

`ToolDeclaration.produces_file_changes: bool = False` 为静态公开声明，上述三个工具为 `True`。
宿主通过声明判断是否展示文件差异，不通过工具名判断。Shell 不提供此记录。

HITL 的审批请求包含 `file_changes: list[dict]`；没有文件预览的工具返回空列表。
工具运行时通过 `ToolDefinition.preview(arguments, context) -> Awaitable[ToolOutput]` 提供无写入预览，
与实际执行共用变更计算。预览先检查路径、能力策略、参数及匹配条件；失败直接返回工具错误，不发审批请求。
审批哈希与参数保存在引擎内部的单次调用状态，不接受模型参数伪装。
正式执行发现 `before_sha256` 不匹配（包括审批时不存在、执行时已创建），拒绝并报
`文件在审批期间已被修改`；审批后参数被插件修改也拒绝。审批响应不支持修改参数或分段接受。

### 压缩状态与宿主操作

compress 的 `PluginDeclaration.host_operations` 为
`("get_compaction_state", "compact_session")`，其他插件默认空元组。
这是宿主操作声明，**不会注册进模型工具 Schema**。

```python
from dataclasses import asdict
from axc_agent_engine.host import CompactionState

state = await agent.get_compaction_state(session_id)
state = await agent.compact_session(session_id)
# CompactionState(summary: str, rounds_covered: int, round_count: int, updated_at: float)
# asdict(state) 可用于 WebUI 响应；时间字段为 UTC Unix 秒。
```

查询返回持久化边界的公开投影；严格查询不存在时抛 `NotFoundError`；试探用 `find_compaction_state` 返回 `None`。
`round_count` 是已完成的模型/工具轮次计数，`rounds_covered` 是最近成功摘要覆盖的轮次，
不是 buffer 字符串条数。每满 `summary.after_rounds` 个新增轮次，使用“已有摘要 + 新轮次内容”生成新摘要。
原始需求、权威依赖证据和必要工具回执继续走独立保护通道，不由摘要替代。

手动压缩立即合并尚未覆盖的轮次、保存边界，返回最新 `CompactionState`。
会话运行或排队中立即报 `会话运行中，不能压缩`；手动压缩期间新运行受同一会话互斥保护。
未加载 compress 抛 `MissingServiceError`；摘要关闭、没有可压缩轮次或边界持久化关闭抛 `StateConflictError`；空 session_id 抛 `InvalidArgumentError`。严格查询没有成功边界时抛 `NotFoundError`。
不同会话可以继续运行。摘要失败保留旧成功边界并抛出原异常，不返回旧摘要冒充成功。

### 事件订阅

自动压缩事件进入现有 `agent.stream_run()` 运行流，在下一模型轮次之前交付。
此外，自动与手动事件都进入引擎公开的 `host.events: asyncio.Queue[Event]`；
宿主持续消费该队列即可接收无活动运行流时的手动压缩事件。队列是单消费通道，宿主负责向多个 UI 订阅者分发。
同一自动事件同时可见于运行流和队列，宿主应选择一个通道展示，避免重复。

```python
event = await host.events.get()
# event.type 为 EventType.CONTEXT_COMPACTED 或 EventType.CONTEXT_COMPACTION_FAILED
# 数据位于 event.metadata，与其他引擎运行事件格式一致。
```

成功 `context_compacted` 的 metadata：`agent_name`、`session_id`、`trigger`（`auto` / `manual`）、
`rounds_covered`、`tokens_before`、`tokens_after`、`summary`、`created_at`。
`summary` 是完整摘要；时间为 UTC Unix 秒。token 数按现有字符估算法估算被摘要部分
（已有摘要 + 新增轮次）及替换摘要的大小，不是供应方 usage，也不包含未参与摘要的受保护协议或工具 Schema。

摘要生成或边界保存失败发 `context_compaction_failed`，metadata 包含
`agent_name`、`session_id`、`trigger`、`error`，随后继续抛出异常。
调用前置条件不满足直接报错，不伪造“已尝试压缩”事件。所有状态与差异均由引擎提供，宿主不需要读取工作目录。


## 任务插件提交工具与验收器声明

`submit_task_result` 和 `replace_failed_task` 由任务插件的执行边界注入本次运行的工具注册表，
不属于 collaboration 的静态工具清单，不会改变共享 Agent 的注册表或暴露给普通会话。
结果工具 Schema 随当前契约生成；协作工具的 `checks` Schema 随宿主 `VerifierRegistry` 声明生成。
宿主必须通过 `register(id, verifier, *, description, rule_schema)` 注册验收器，英文说明供模型发现用途，
Schema 供模型填参及引擎提交前严格校验。完整协议与错误行为见 [TASK_RUNTIME.md](TASK_RUNTIME.md)。

`submit_task_result` 使用 `ToolDefinition.on_call` 持久计数，`ends_run` 在成功时结束本轮工具序列和模型循环；
`replace_failed_task` 记录处置后继续运行。两者的
`tracks_effects=False` 表示它只执行受事务保护的协议元数据操作，不登记外部写入意图。
普通插件写工具保持 `tracks_effects=True`；不能用它跳过外部写入保护。

`exclusive_host_operations` 必须是 `host_operations` 的无重复子集。压缩插件仅将 `compact_session` 声明为互斥操作；引擎只执行通用声明，不认识压缩插件实现。

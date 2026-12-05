# 契约任务运行时

[文档目录](README.md) · [项目规范](../AGENTS.md)

本模块用于跨 Agent 工程协作。`done` 是一次 Agent 运行结束；只有宿主验证器通过后，任务才进入
`accepted`。自然语言保留在原始需求和目标中，身份、引用、约束、状态和结果通过严格的版本化 JSON 传递。

领域实现位于 `plugins/runtime/task_runtime/domain/`，消费者使用 `TaskRuntime` 与 `DelegationPort`。
这里的 Agent 间协作是进程内的任务能力，不是外部标准 A2A 网络协议或远程任务服务。

## 插件边界

任务领域完整归属 `plugins/runtime/task_runtime/`，不属于 `kernel/`。公开 `contracts.py` 只定义
`TASKS`、`TaskRuntime`、`DelegationPort` 和需求访问接口；`models.py`、`ports.py`、
`resources.py`、`proposals.py` 与 `verification.py` 提供数据及宿主扩展契约，导入它们不会加载领域运行时。
collaboration、swarm 在各自 `manifest.json` 的行为入口中声明 `tasks.runtime` 依赖，
绑定公开 `TASKS` 键并取得受权限约束的委派接口；
不读取任务绑定、存储、内部服务或验收器注册表。任务 POR 通过公开 ReAct 工厂服务使用执行循环。

宿主存储适配器位于 `adapters/storage/`。任务插件只使用显式注入的资源，关闭时停止并收拢任务，
不关闭宿主提供的存储。任务身份仅存在于任务领域，通用并发配额不携带 task_id。
任务插件的运行时入口发布 `tasks.runtime`，依赖 `runtime.agent_lookup`、`runtime.react_loop_factory`
和 `runtime.tool_policy`；宿主提供兼容服务即可，不锁定其他插件的具体实现。

## 宿主配置

```python
from pathlib import Path
from axc_agent_engine.host import create_host
from axc_agent_engine.host import TaskResources
from axc_agent_engine.host import SQLiteTaskStore
from axc_agent_engine.host import FileTaskArtifactStore
from axc_agent_engine.host import VerifierRegistry
from axc_agent_engine.host import task_runtime_plugin

state_root = Path("./state")
state_root.mkdir(exist_ok=True)
artifact_root = state_root / "artifacts"
artifact_root.mkdir(exist_ok=True)
store = SQLiteTaskStore(state_root / "tasks.sqlite")
await store.initialize()
artifacts = FileTaskArtifactStore(artifact_root)
verifiers = VerifierRegistry()
verifiers.register_verifier(
    "project_tests_v1", project_tests_v1,
    description="Run the project's independent delivery checks; no additional rule parameters.",
    rule_schema={"type": "object", "additionalProperties": False},
)
host = create_host(runtime_plugins=(task_runtime_plugin(TaskResources(
    scope_id="project-a", store=store, artifacts=artifacts, verifiers=verifiers,
    max_concurrent=4,
)),))
tasks = host.tasks
```

上例中的 `project_tests_v1` 由宿主实现，不能用恒为 true 的函数占位。完整可运行宿主示例见
[examples/10_task_runtime/run.py](../examples/10_task_runtime/run.py)。先注册验收器，再初始化使用协作工具的 Agent，
使工具 Schema 反映宿主实际提供的声明。

所有资源都由宿主显式提供。普通单 Agent 对话不要求 TaskResources；加载 collaboration 或 swarm
必须提供这些资源。资源对象不能放进 YAML。SQLite 使用 WAL 和原子事务；内存实现用于测试或明确选择的
临时场景。文件产物存储使用内容及来源哈希，不会为了容量回收仍有引用的产物。

`scope_id` 必须由宿主认证结果确定。不要直接信任请求体提供的租户名称。一个 Runtime 绑定一个 scope。
宿主服务 API 是可信接口，不应原样暴露给模型或未认证网络调用者。

## 身份与状态

| 身份 | 含义 |
| --- | --- |
| `scope_id` | 宿主可信身份确定的隔离范围 |
| `task_id` | 持续跟踪的一件逻辑工作 |
| `attempt_id` | 一次实际尝试；重试创建新身份 |
| `run_id` | 本次 Agent 执行身份，与其 checkpoint 对应 |
| `idempotency_key` | 同一 scope 内提交命令的稳定去重键 |
| `session_id` | 会话历史范围，不替代任务或执行身份 |

任务状态、尝试执行状态和副作用结算分别记录。一次模型运行结束不等于任务通过验收，
等待超时不等于执行取消，执行停止也不证明外部写入已撤销。

正常提交直接保存为 `ready` 或等待依赖的 `blocked`，成功主流程为：

```text
ready → running → submitted → verifying → accepted
```

| 状态 | 当前含义 |
| --- | --- |
| `draft` | 协议定义的不可领取状态；正常提交接口不保存未校验草稿 |
| `ready` | 契约及执行条件已校验，可以竞争领取 |
| `running` | 当前尝试持有执行所有权和有效租约 |
| `submitted` | 候选结果已持久化，尚未完成独立验收 |
| `verifying` | 正在验收绑定特定契约和候选哈希的结果 |
| `accepted` | 所有必需检查和依赖条件通过，结论仅适用于绑定版本 |
| `blocked` | 依赖未满足或执行、效果仍需核对；具体原因保存在记录中 |
| `failed` | 当前任务已确定失败，不能继续用原任务尝试推进 |
| `cancel_requested` | 取消请求已持久化，尚未完成执行停止和效果结算 |
| `cancelled` | 已停止且结算条件满足，不表示已发生效果被回滚 |
| `superseded` | 尚未接受的旧版本任务失去执行资格，需要宿主提交新契约 |

`accepted/failed/cancelled/superseded` 是终态，不因迟到通知或其他批次成员失败而互相覆盖。
状态变更检查 `state_version` 和必要的尝试所有权；接受与取消发生竞争时，以存储事务结果为准，
另一方不能绕过版本检查。验收拒绝是否回到 `ready` 取决于尝试预算和效果结算，详见下文。
尝试的 `finished/failed/cancelled/interrupted` 与 `known/outcome_unknown` 结算状态也不能相互替代；
Agent 未给出合法终止事件时是协议失败，不能作为空内容成功。

## 需求与任务

```python
from axc_agent_engine.host import AcceptanceCheck, RequirementRef, RequirementRevision, TaskContract

await tasks.requirements.create(RequirementRevision(
    scope_id="project-a", requirement_id="R1", revision=1,
    source_text="计数必须为正整数，缺失或额外字段应被拒绝。",
))
contract = TaskContract(
    scope_id="project-a", task_id="counter", agent_name="worker",
    objective="实现并验证计数结果",
    requirements=(RequirementRef(requirement_id="R1", revision=1),),
    output_schema={
        "type": "object", "properties": {"count": {"type": "integer", "minimum": 1}},
        "required": ["count"], "additionalProperties": False,
    },
    checks=(AcceptanceCheck(
        check_id="counter-tests", verifier_id="project_tests_v1", requirement_ids=("R1",),
    ),),
)
await tasks.submit_task(contract, idempotency_key="request-123")
result = await tasks.execute_task("counter")
```

先加载名为 `worker` 的 Agent 并注入其模型；提交时会检查 Agent、验收器和输入产物是否存在。
相同 scope 内相同幂等键和相同契约返回已有任务；改变内容会报冲突。任务 ID、尝试 ID、run ID、
会话 ID 分别管理。每次尝试使用独立 Agent 会话，重试不会自动混入别的任务历史。

契约提交后不可修改。需求变更用 `requirements.revise(new_revision, expected_revision=expected_revision)`。
旧结果仍保留为历史事实，但不能作为新版本任务的当前验收依据。运行中的旧任务会请求取消，
其后代和传递依赖的消费者同步失效；直接与间接依赖的旧版本结果都不能用于新任务。
模型调用、写入登记、领取和提交同时检查祖先的状态、尝试身份与租约。
已发布的需求原文、约束和必要输入不能被压缩插件删除或改写；
发生这种情况时，在调用模型之前显式失败。

`RequirementRevision.source_text` 与 `unresolved` 由宿主维护；未决项未解决时拒绝执行。
模型可以提出解释或修订建议，不能把自己的假设写成已授权需求。当前没有自动澄清对话工具。
子契约的需求必须来自父契约的同一版本，继承约束不能删减或放宽，输入、路径范围及委派预算也受校验。
现有约束类型为 `semantic`、`allowed_paths`、`forbidden_capabilities`；前者保留语义要求，
后两者提供相应的机械检查。任意自然语言约束是否等价、API 是否兼容，仍由宿主业务验收判断。

需求换版在同一事务中传播到父子关系和传递依赖：待执行旧任务变为 `superseded`，
运行、提交或验收中的旧任务请求取消；待核对的效果仍须结算。已接受结果保留历史事实，
但不再满足新版本。宿主显式提交新契约；插件不自动创建替代任务或复制旧验收结论。

协议严格拒绝未知字段、错误类型、非法枚举和不支持的版本。`metadata` 不能承载隐含权限、
任务状态或验收通过标记；身份和权威字段以运行时验证的记录为准。运行对象、回调和客户端也不能写入任务协议。

Schema 使用 Draft 2020-12，校验嵌套字段、额外字段和格式。仅允许本地引用；禁止外部引用和资源重定位。
必要上下文预算目前按 UTF-8 字节声明为 `ExecutionPolicy.required_input_bytes`；超限报错，不能静默截断。
读取产物前先按其声明的大小计算 Base64 最小开销，必然超预算的内容不加载到内存；组装后仍校验完整输入大小。
这不是模型 tokenizer 的 token 窗口检测，宿主仍需设置合适的模型窗口和输出预算。

## 模型实际输入、依赖证据与无损压缩

任务输入包含 `contract`、`requirements`、`inputs`、`dependencies` 与 `protocol`。
`requirements` 保留原始 `source_text` 和版本，`contract.objective` 只是从属目标。
协议说明使用英文；用户、宿主和上游提供的业务内容不翻译。

每个已验收依赖以 `DependencyContext` 进入模型输入：

- 权威 `status`、`state_version` 与候选 `candidate.output` 分开，不能用候选里的 `done` 代替状态。
- `scope_id`、`task_id`、`attempt_id`、`contract_hash`、`result_hash` 标识确切来源。
- `requirements`、`requirement_sources`、`constraints`、`objective` 和 `checks` 保留核对依据。
- `candidate`、独立 `verifications`、完整产物引用及 `branch_replacements` 保留交付与处置证据。

依赖必须是 accepted 且需求版本仍有效，否则不能作为当前交付依据。
`inspect_task` / `wait_task` 的观测还会展示失败状态、原因、结算及核对状态；该投影不暴露 worker、
租约、工作区根路径或执行凭证。权威存储中仍保存完整记录，模型拿到的是专用白名单投影。

上下文以 `$context_ref` 引用完全相同的值，以 `$context_text` 编码原文中的精确重复，
保留字面值时使用 `$context_literal`。这些是可逆的上下文编码，不能用于候选引用缩写；
提交参数仍须填写完整值。普通历史可以滚动摘要，必要原文、契约、依赖证据和工具协议记录不能有损摘要。
发布产物和查询/等待任务使用 `ToolOutput.context_records` 保存必要工具回执，独立于普通 durable 工具清单、
字符裁剪及条数淘汰；同一资源键的新观测替换旧观测，当前记录仍携带其尝试和失败历史。

`ContextManifest` 记录 task/attempt、契约哈希、需求原文版本、输入产物引用、依赖上下文哈希、
`prompt_hash`、UTF-8 `prompt_bytes` 与 `builder_version`。`prompt_hash` 用于输入审计，不参与契约 digest。
所有插件处理之后、供应方调用之前检查必要任务输入和工具证据是否还在实际请求中。
`required_input_bytes`（默认 64000）约束必要协议字节；模型输入预算另按配置估算消息及工具 Schema，
保留输出空间。任何一项超限都明确失败，不增大预算或静默删减证据。估算不等于供应方 tokenizer 的精确计数。

## 标准产物引用

此处 `ArtifactRef` 从 `axc_agent_engine.host` 导入；不要与通用工具附件的 `ToolArtifactRef` 混用。
模型可见的任务 `ArtifactRef` 统一有八个必填字段：
`protocol_version`（整数 1）、`scope_id`、`artifact_id`、`content_hash`、`size`（字节）、
`media_type`、`producer_task_id`、`producer_attempt_id`。
发布工具返回、候选 Schema 和依赖中的引用使用同一格式；同内容不同生产者的引用不可混用。

委派的 `output_schema` 可直接引用标准定义，不必手写字段：

```json
{
  "type": "object",
  "properties": {"artifact": {"$ref": "#/$defs/ArtifactRef"}},
  "required": ["artifact"],
  "additionalProperties": false
}
```

根 Schema、嵌套属性或数组 items 都可使用此引用。提交契约前任务插件将标准定义写入 `$defs` 并固定 digest，
拒绝覆盖保留定义和外部引用。执行方逐字段复制发布工具返回的引用。
上例的业务 `output.artifact` **不代替**候选顶层 `artifacts`：要交付的产物还须列入 `CandidateOutput.artifacts`，
父任务转交时也保留完整引用，验收器才能按交付清单核对。缩写 ID、伪造哈希或无权访问的来源明确拒绝。

## 只读列表与按需 Agent 解析

```python
from axc_agent_engine.host import TaskPage, TaskQuery, TaskStatus

page: TaskPage = await host.tasks.list_tasks(TaskQuery(
    statuses=(TaskStatus.READY, TaskStatus.BLOCKED), roots_only=True, limit=50,
))
if page.next_cursor is not None:
    next_page = await host.tasks.list_tasks(TaskQuery(
        statuses=(TaskStatus.READY, TaskStatus.BLOCKED), roots_only=True,
        after=page.next_cursor, limit=50,
    ))
```

`TaskQuery` 默认查询当前 TaskResources.scope_id 中所有状态；可组合 statuses、parent_task_id、agent_name；roots_only 只选根任务，与 parent_task_id 互斥。after 默认空串，非空时是严格排除该 ID 的任务 ID 游标；limit 为 1–1000 的整数。按 task_id 升序，先过滤后分页，TaskPage.items 是 tuple，无匹配时为空；有后页时 next_cursor 为本页末条 ID，否则 None。单页使用只读事务；不同页不是跨请求快照，期间状态变化会改变匹配集合。状态查询复用存储分页入口，其余条件在该只读事务内逐页过滤，不一次载入完整历史。TaskQuery/TaskPage 遵循任务 DTO 校验与序列化契约。

`TaskResources.agent_resolver: TaskAgentResolver | None` 可注入 `async (agent_name: str) -> Agent`。未提供时使用 Host 已加载 Agent 查询；提供后以该解析器为唯一来源，不在失败后退回 Host 查询。提交时等待解析以验证引用，执行和根核对时再次解析，因此宿主应自行缓存/复用并发装配中的 Agent。重启后的 worker 可直接从持久队列按需加载 Agent。解析器返回 None 抛 TaskNotFoundError，非异步回调或其异常明确传播；任务执行中的解析失败记录为该尝试失败。Host/解析器仍负责实例装配与关闭，任务插件不接管其模型或资源。

## 执行、等待和恢复

- `execute_task(task_id)` 执行一次可领取的尝试，并返回实际任务记录。已完成任务不会重复运行。取消等待该方法的协程只停止等待，内部 worker 继续；请求停止任务须调用 `cancel_task`，停止并等待当前 Host 的全部任务使用 `await host.close()`。
- `wait_task(task_id, timeout_seconds=None)` 等待结果；None 不限时，仅自身有限等待到期抛 `TaskWaitTimeoutError`，后台执行继续；工具或验收器自身抛出的 `TimeoutError` 原样传播，不误报为等待超时。
  等待启动的子任务若已把协议/候选失败持久化，返回该失败记录（含 reason、settlement、核对状态），
  不把失败当成功或自动重试；与查询此前已失败的任务一致。宿主直接 execute_task 在核对完成后仍抛出原异常，即使核对改变了任务状态也不以新记录代替异常；随后可 get_task 读取核对结果。
  未持久化的错误及意外运行/存储错误继续抛出。
- `submit_tasks(tuple[TaskSubmission, ...])` 原子提交依赖图，支持批内前向引用；环和任一无效成员使整批回滚。
- `execute_tasks(tuple[task_id, ...])` 保留每项的结果；一项失败或等待者取消不能重写其他项的已完成事实。
- `run_workers(poll_interval_seconds=0.1)` 是宿主主动运行的后台 worker。它扫描持久就绪记录、恢复过期租约并领取工作。Agent 尝试异常完成持久结算、错误事件和必要核对后，仅影响该任务，worker 继续消费其他任务；调度/存储/验收器/核对运行自身或清理故障仍抛出并停止循环。不会将异常当作验收质量反馈重试。
- `get_task_events(task_id, after_sequence=0)` 读取持久事件；按单任务 sequence 续读，无须从临时聊天中恢复状态。

```python
import asyncio

worker = asyncio.create_task(tasks.run_workers())
# 服务退出时：
await host.close()
await worker
```

任务记录本身是持久待执行队列，事件与状态在同一事务提交。本实现没有额外的网络通知发送器或 outbox；
不向瞬时 pub/sub 发布权威任务命令。需要外部消息系统时，由宿主读取事件游标并负责投递和确认。

领取、续租和提交检查所有者、状态版本和 fencing token。多个 worker 竞争同一任务时只有一个执行者。
父任务等待后代时释放引擎、Agent 和任务并发配额，会话互斥仍保留。
等待被取消或异常结束时不重新争抢执行配额，避免停止过程被无关任务阻塞。
`max_depth`、`max_children`、`max_total_tasks`、`max_attempts` 和 `max_result_submissions` 约束委派与结果修正；子任务不能扩张继承的预算。
执行截止时间为 `execution_timeout_seconds`，与等待超时、工具超时分开。

任务依赖图不能成环；同一 Agent 参与不同任务的调用链不等于任务依赖环。
所有声明依赖都必须 `accepted`，当前没有可选依赖或部分成功即接受的策略。
父任务当前尝试的子任务也必须通过，或按 `replace_failed_task` 保存合法替代证据；
批量执行始终保留各项实际状态。上述限制不是跨任务 token/费用账本，也没有独立的验收器并发配额池。

### 持久化与外部效果边界

`TaskStore` 将需求版本、幂等记录、契约、尝试、状态和事件纳入同一事务边界。
提交任务的去重与创建、领取的版本与租约更新、候选提交、验收接受、取消传播及需求换版都不能拆成
互不协调的写入。事件只有单任务递增 `sequence`，不保证跨任务总排序；游标查询不是推送订阅。
去重记录应覆盖允许重放的提交生命周期，不能因通知丢失或调用方先退出而再次创建同一逻辑任务。

产物先写成完整不可变对象，再由任务事务提交引用。后一步失败可能留下孤儿产物，当前保留对象，
由宿主按引用和保留策略清理。`CheckpointStore` 与 `TaskStore` 不属于一个跨资源原子事务；
恢复不会因此无条件重放旧模型调用或工具写入。

租约时间来自任务事务；SQLite 参考适配器在事务内读取执行进程的 `time.time()`，内存实现可注入时钟。
这不是跨机器统一时钟。fencing token 可拒绝旧执行者提交任务状态，但不会自动阻止已发出的外部请求。
外部资源若需要拒绝旧写入，必须由适配器验证 token；否则需依靠隔离、业务幂等或结果核对。
持久去重也不承诺任意外部操作严格执行一次。

## 取消与副作用

通过 `cancel_task` 取消任务或停止 `run_workers` 后台循环时，Verifier 的清理操作若失败，调用者会收到该原始异常，持久尝试保留错误和待核对效果；
不会把清理失败改写成普通取消成功。已有文件及不可变补丁仍可核对，关闭和重启不会擦除证据。

```python
await tasks.cancel_task("counter", expected_version=None, reason="用户停止")
```

取消先持久化请求，再停止本地执行及后代。新的模型调用和工具写入会检查当前租约和祖先状态。
取消本地协程不代表外部写入已经回滚：无法确认的执行进入 `blocked`，attempt 的 settlement 为
`outcome_unknown`。工作区不会因此自动删除。

内部关闭先停止并等待执行及租约监控；续租与任务完成竞争时，监控处理终态后仍履行已收到的清理取消，不继续永久等待。随后在同一存储事务内核对当前 attempt、worker、fence 和有效租约，取消并结算。续租等合法更新不会因关闭前读到旧 state_version 而误报取消冲突；公开 `cancel_task(expected_version=整数)` 仍严格拒绝过期版本，不自动重试。
已接受、失败、取消及已 blocked 的同次尝试保留原结论；旧尝试不能取消后来领取的新尝试。验收后回到 ready 的任务只取消排队，不重写上次尝试。未开始执行的已提交领取可以 known 结算；执行已开始或后代尚未结算时保留 outcome_unknown。重复请求及关闭不会再次打断正在进行的清理。

SQLiteTaskStore 的初始化、读取和事务在确认取消前等待自有线程结束；已提交的写入不会因取消回滚，随后发生的存储错误仍抛出。取消事务失败时不会伪造取消记录：关闭报告错误，已有持久状态保留；运行消费者停止后可重试关闭，重启按租约恢复与效果核对处理未结算尝试。模型、工具或验收器清理错误也必须保留，不能转成普通取消成功。
已形成的执行异常不会因取消打断结算或收尾而丢失；收尾完成后仍交付原异常，执行与监控同时失败时保留在异常组中。持久记录已进入 blocked 不代表执行协程已完成收尾。

初始化的上下文来源读取、上下文挂载及模型/工具权限检查在事务内先验证当前所有者和租约，再识别已提交的取消请求。有效所有者遇到取消时进入正常取消结算，不把该次停止报成初始化状态冲突；过期或外来所有者、没有取消请求的非法状态、重复或错误上下文仍明确失败。父任务取消在同一事务内撤销后代执行权，尚未完成初始化的子任务也遵循这一边界。

用户停止使用显式 `expected_version=None`：取消事务读取当前状态并原子请求停止，同一事务取消当时的后代，不依赖之前读取的版本。已终态的记录原样返回；已请求取消时不改写原因、不重复追加事件，未知效果仍须核对。不存在的任务仍抛 `TaskNotFoundError`，不会为尚未提交的 ID 建立禁止未来执行的记录；宿主须停止派发并收拢在途提交。请求提交后仍须等待原 `execute_task` 或关闭完成，不能把请求返回当作底层执行已结束。已取消的排队或在途领取由执行等待方收到实际取消记录，不重新竞争执行槽；主动取消等待者本身仍只停止等待。

确实要求“只取消我看到的这一版”时，继续传显式整数版本；过期版本仍抛 `REVISION_CONFLICT`，终态操作仍抛状态冲突，布尔、浮点和字符串不充当版本号。`expected_version` 仍是必填关键字参数，没有省略默认值。模型委派工具的版本字段仍为严格整数，None 模式只扩展宿主任务入口；不新增别名、兼容分支或自动重试。

当前模型、工具和存储资源协议没有统一的强制终止入口。取消和关闭依赖协作退出；SQLite 忙锁等待有超时，但同步事务回调、已启动线程和不响应取消的外部执行不能由引擎安全强杀。因此当前接口不提供通用的硬急停时限保证。需要强制终止的宿主须提供可独立终止的执行单元或服务端取消能力，并确认资源真实结束；不得用取消状态或超时替代确认，也不能提前关闭仍被使用的共享资源。

工具执行前持久记录写入意图；失败、超时或中断后未结算的写入阻止候选提交。即使写入已知完成，
若可能影响工作树外部且业务验收拒绝，仍会阻止自动重试，避免重复收费或重复发布。
只有本次尝试工作树内的已知效果、且导出补丁已绑定到候选时，验收拒绝按普通失败处理：
剩余 `max_attempts` 预算允许时进入 `ready`，否则 `failed`。这不改变未知写入和未结算后代的保护。
宿主仍可核对外部系统后调用：

```python
from axc_agent_engine.host import EffectResolution

record = await tasks.get_task("counter")
await tasks.reconcile_effects("counter", expected_version=record.state_version, resolution=EffectResolution.SAFE_TO_RETRY)
# 或 "stop_with_known_effects"，明确停止而不重试。
```

这个接口保持为宿主对核对结论的声明，不是引擎自动查询外部系统。模型使用下述独立的 `reconcile_task`，不调用宿主 `reconcile_effects`。
如果取消请求已存在，核对后进入 cancelled；不会因为 safe_to_retry 就忽略用户取消。
`AttemptRecord.reconciliation_required` 独立记录是否仍需核对；即使 settlement 已是 known，
验收拒绝且可能涉及外部效果的写入，也不能被后续取消或需求更新直接改写成已结算终态。
父任务失败、租约恢复或验收拒绝会取消尚未结束的后代；存在未结束或待核对的后代时，必须先处理后代再核对父任务。

重启后调用 `recover_tasks()` 或启动 `run_workers()`，过期的在执行任务进入核对流程。现阶段不自动恢复旧 Agent
checkpoint：核对允许重试时创建新 attempt/run，旧运行身份、效果意图和事件保留。已有单 Agent checkpoint
功能继续可用。任务 checkpoint 保存独立于普通 metadata 的 `task_attempt` 标记，普通恢复和分叉入口会直接拒绝，
不能用它绕过 TaskRuntime 复活任务执行者。关闭运行时会等待尚在提交的领取事务并结算未开始执行的尝试。

## 模型核对未知写入

`inspect_task` / `wait_task` 返回 `blocked` 且 `reconciliation_required=true` 的任务时，模型投影增加
`unknown_writes`。每项直接来自持久 `TaskEffect`，包含 `effect_id`、`tool_name`、完整原始 `arguments`、
`started_at`、`partial_result`（无已知部分结果时为 null）。执行前记录参数，执行后记录实际工具输出；
工具异常、断连和超时不能推断为没有写入。

collaboration 的 `reconcile_task` 使用严格参数：

```json
{
  "protocol_version": 1,
  "task_id": "child",
  "expected_version": 12,
  "resolution": "safe_to_retry",
  "evidence": [{"protocol_version": 1, "tool_call_id": "read-ledger-1", "finding": "The external ledger contains no matching write."}],
  "effects": [{"protocol_version": 1, "effect_id": "effect-1", "observed": "not_applied"}]
}
```

- 普通执行只能核对当前子树的后代；不能核对自己、祖先、兄弟、其他 scope 或已失效祖先尝试的任务。
- `expected_version` 必须等于当前权威版本；先结算所有后代，否则错误列出未结算 ID。
- `evidence` 至少一项。引擎核对实际工具调用日志：调用属于核对者当前尝试，声明为 `is_read_only=true`，
  在目标本次进入 blocked 后发起并成功完成。失败、未完成、旧尝试和不存在的调用均不能充当依据。
  `finding` 非空，但它仍是模型的判断，任务插件不声称能证明任意自然语言判断与外部事实一致。
- `effects` 精确覆盖全部未知 `effect_id`，不能重复、遗漏或增加。`observed` 只能是
  `applied`、`not_applied`、`partial`。只有全部 `not_applied` 才允许 `safe_to_retry`；
  同次尝试若另有已知写入、已请求取消、已耗尽 `max_attempts` 或需求版本失效，也不能安全重试。
- 无效提案在写入前返回可修正工具错误；审批后在同一存储事务重新校验版本、依据、权限和状态。
  不创建普通外部写意图，也不自动补全证据、猜测效果或重放操作。

核对成功把不可变 `ReconciliationRecord` 写入目标最后一次 `AttemptRecord.reconciliation`，包含提案、
真实只读调用快照 `observations`、`reconciled_by_task_id`、`reconciled_by_attempt_id`、`created_at`，以及
`approval: {status: "approved" | "not_required", request_id: string | null}`。原始效果日志保留。
`safe_to_retry` 转 `ready`；`stop_with_known_effects` 转 `failed`，原因是 `model_reconciled:<resolution>`。
已请求取消时停止核对保留取消优先级，转 `cancelled`，不会复活任务。核对不是验收：失败子任务仍须按
`replace_failed_task` 规则被覆盖，新交付仍须宿主独立验收。进入 `ready` 只是允许宿主调度下一次尝试。

只读调用由 `TaskTransaction.read_observations(task_id, attempt_id)` /
`save_read_observation(task_id, attempt_id, observation)` 持久化在独立证据日志中，完成后不可变。
读取证据不会增加任务 `state_version`，避免读取本身使乐观锁版本失效。Memory/SQLite 参考存储均实现此接口；
自定义宿主存储须实现相同原子性和不可变规则。当前 `TaskEffect.arguments` 必填，不兼容缺失原始参数的旧写意图。

### 宿主审批接入

`reconcile_task` 声明 capability `task_reconcile`、风险 `moderate`。宿主须在 Agent 能力策略中授权；
是否审批由 `human_in_the_loop` 的 `risk_threshold` / `auto_approve` 决定，未加载该插件则记录为无需审批。
审批请求 `type=approval_request` 的 `reconciliation` 包含目标 ID/目标、`unknown_writes`、提案的
`resolution/evidence/effects`，以及证据调用的真实工具名、参数和结果摘要 `observations`。
拒绝返回“用户拒绝了核对结论：<原因>”，模型可补充依据再提交；任务和效果不因此被结算。
缺少人工交互通道会明确拒绝，不默认为已审批。

宿主通过 `TaskResources.run_options` 为每个任务运行提供 Agent 运行资源：

```python
from axc_agent_engine.host import InteractionChannel
from axc_agent_engine.host import TaskRunIdentity, RunOptions

channels: dict[str, tuple[TaskRunIdentity, InteractionChannel]] = {}

def task_run_options(identity: TaskRunIdentity) -> RunOptions:
    channel = InteractionChannel()
    channels[identity.run_id] = (identity, channel)
    return RunOptions(interaction_channel=channel)

# TaskResources(..., run_options=task_run_options)
```

回调必须返回 `RunOptions`，通过 `interaction_channel` 提供人工交互资源。
`TaskRunIdentity` 包含 `scope_id/task_id/root_task_id/attempt_id/run_id/kind`：根任务的 `root_task_id`
等于自身 ID，任意层级子任务指向同一个根 ID，根核对运行仍指向被核对根任务，不要求宿主遍历父链。
`kind` 为 `execution` 或 `reconciliation`。根核对使用独立 ID 作为 session/attempt/run 身份，
不得复用普通执行通道，也不得覆盖运行时 `run_id`。

宿主为每个通道启动并管理一个出站消费者，用 `async for` 处理 `approval_request`、`question`、
`request_closed` 和最终 `run_closed`。应答入口独立调用 `channel.reply_to_request(request_id, reply=payload)`；
每个请求最多接受一次回复，不存在或已结束时报 `InteractionRequestClosedError`。
引擎在 Agent 运行结束时关闭通道，包括失败、取消和根核对无结论；宿主不再扫描任务记录判断提示是否过期。
通道结束表示该模型运行结束，**不代表任务已通过独立验收**；正常候选的宿主验收发生在其后。
完整消息字段与取消、超时语义见[人工交互协议](PLUGIN_DECLARATIONS.md#人工交互通道)。

### 根任务的单次核对运行

task_runtime 插件的 Agent 执行适配器在根任务因自身未知写入 blocked 后自动启动一次独立核对运行，
也会在 `recover_tasks()` 中处理重启前尚未启动的核对。使用根任务的同一 Agent，但只暴露只读工具和作用于自身的
`reconcile_task`，不提供结果提交、委派或写工具；即使选择 POR 也直接进入只读 ReAct。
核对沿用原工作区用于读取，不创建新工作区或提交补丁。必需上下文和只读证据回执受完整性与预算检查保护，
不依赖模型摘要保留。核对仍受能力门禁、模型轮次、执行超时和同样的审批规则控制。

`TaskRecord.reconciliation_runs` 持久记录独立 `run_id`、目标 `attempt_id`、`blocked_version`、
所有者、开始/到期时间、状态（`running/completed/no_conclusion`）及错误。
启动/结论/无结论事件携带 `TaskEvent.reconciliation_run_id`；普通任务事件不会冒用该 ID。
同一次 blocked 转换最多领取一次，重启、重复 execute 或并发 worker 不能再领取。
没有结论或运行过期则保持 blocked，原因“核对运行未给出结论”；实际执行错误继续抛出并保存在记录中。
根核对自身的 `execution_timeout_seconds` 到期抛 `ExecutionTimeoutError`，消息含任务 ID，
即使回调吞掉取消后返回也不算正常完成；尚未提交结论的运行记录为 `no_conclusion` 并保留错误。已经提交的核对结论不会被后续清理失败改写。供应方自身或取消清理抛出的
`TimeoutError` 保留原异常，不改报核对超时。
取消请求不会自动启动新的模型运行；子树仍有未结算后代时根任务也不能跳过它们直接核对自己。

宿主通过 `host.tasks` 使用任务服务，由显式挂载的任务插件调用已注册 Agent 执行核对；不直接构造领域运行时或注入其内部执行器。宿主仍可通过 `reconcile_effects` 声明独立核实后的结论。普通 Agent checkpoint 恢复接口不能绕过任务核对。

## Agent 工具

collaboration 提供：

| 工具 | 行为 |
| --- | --- |
| `agent_list` | 按宿主配置的 allow/deny 规则列出可用 Agent |
| `delegate_task` | 提交子任务提案；原始需求版本、scope 和父任务由任务运行时确定 |
| `inspect_task` | 查询当前任务及其后代的模型可见状态、结果和验收投影；拒绝祖先、兄弟及跨 scope 访问 |
| `wait_task` | 执行或等待后代，等待到期仍返回实际状态 |
| `cancel_task` | 按 expected_version 提交取消请求 |
| `publish_task_artifact` | 把 UTF-8 内容写为当前尝试产生的不可变产物 |
| `reconcile_task` | 用当前尝试的成功只读调用证据核对后代的未知写入；受 `task_reconcile` 能力及宿主审批策略控制 |

swarm 提供 `delegate_tasks`，输入 `DelegationBatch`，每项都必须有输出 Schema 和验收规则。
模型不能使用旧的 `message`、`description` 字符串调用来绕开契约。
普通 `agent.run()` 中不能调用这些委派工具；宿主先创建原始需求和根任务。

工具返回经过权限投影的完整协议记录，不包含执行凭证。任务运行时还自动提供两个任务插件工具，
不依赖 collaboration 插件是否加载；普通对话不会收到它们：

- `submit_task_result`：唯一的模型结果提交入口，参数为下列 `CandidateOutput`，其中 `output`
  的 Schema 来自当前契约。工具 Schema 与受保护上下文中的 `candidate_schema` 一致。
- `replace_failed_task`：显式记录失败分支的替代关系，参数见下文。

`submit_task_result` 参数示例：

```json
{
  "protocol_version": 1,
  "output": {"count": 1},
  "completed_requirements": ["R1"],
  "unfulfilled_requirements": [],
  "artifacts": []
}
```

生产者身份和契约哈希由执行适配器填写。模型不能提交 passed、accepted 或自行签发验收记录。
最终文本及 `metadata.task_result` 均不再作为模型结果入口；不提取文本 JSON、不剥离代码围栏。
每次提交（包含参数错误）在当前尝试中计数，契约 `policy.max_result_submissions` 默认 3，子任务不能增加。
结构或输出 Schema 校验失败会作为工具错误返回，模型可在同一次尝试内修正；上限耗尽时明确失败，
错误保留最后一次拒绝原因。模型结束但没有合法提交时明确报错“未提交结果”。
成功提交会立即结束模型循环及本批次剩余工具调用，保存不可变 `attempt.proposed_result`；
`result_submissions` 持久化，不能通过重建服务清零。最终 `accepted` 仍须独立验收。
租约、权限、需求版本失效、存储异常或未知写入不会作为可纠正格式错误继续执行。

`replace_failed_task` 参数：

```json
{"failed_task_id":"old-child","replacement_task_id":"new-child","reason":"Replacement rationale"}
```

两者必须是当前父尝试的直接子任务。旧任务只能处于 `failed` 或 `cancelled`，且无未结算写入；
新任务须独立验收为 `accepted`，覆盖旧任务的全部需求 ID 及版本。
记录保存在 `attempt.branch_replacements`：包含双方任务/尝试身份、替代结果哈希、需求版本、原因和时间。
相同声明重复提交返回原记录；更改既有声明报错。任务查询、依赖证据及持久工具上下文均携带此记录。
提交与验收阶段再次核对证据；没有处置的失败分支或仍未接受的依赖会明确列出 ID 和下一步操作。
`blocked` 分支不因此变成 `failed`：包括验收拒绝但已有写入、未知执行结果的情况，必须先完成模型或宿主核对。
旧任务状态、验收失败记录和产物历史不会被删除。
结果只可引用本次尝试产生的产物、显式输入、已验收依赖或当前尝试下已验收子任务交付的产物。
同一 scope 内无关任务的产物也不能直接夹带进结果。

## 独立验收

验收器是宿主注册的异步 callable：`VerificationInput -> VerificationRecord`。
注册签名为 `register(verifier_id, verifier, *, description, rule_schema)`，两个声明字段均必填。
`description` 是给模型看的英文用途与限制；`rule_schema` 是宿主实际接受的本地 Draft 2020-12 JSON Schema。
注册时校验并复制 Schema。缺少声明或非法 Schema 立即报错；不存在默认验收器。
`delegate_task` / `delegate_tasks` 的 `checks` 用 `oneOf` 按实际注册的 `verifier_id` 枚举分支，
每个分支的 `rule` 使用对应宿主 Schema；本地引用在嵌入时重定位。未知验收器或非法 rule 在写入意图之前
作为工具错误返回，不创建子任务、不登记写入。宿主直接提交非法契约则明确抛错。
WebUI 的 `expected_result`、`python_function` 和 `discussion_format` 由 WebUI 宿主声明并注册，
引擎不内置它们的业务规则，也不自动更改模型选择的验收器。
输入包括候选结果、原始需求版本、不可变产物读取接口和必要子任务/依赖记录；输出绑定 check ID、
verifier ID、契约哈希和候选内容哈希。每个必需检查必须且只能出现一次。
验收返回值在写入存储前再次严格校验，不能用未经验证的模型副本把字符串等值冒充布尔结论。
独立验收不继承父任务的执行绑定或工作区权限。

全部契约 `checks` 都是必需项，不存在仅供参考的检查。执行者不能修改验收规则或自行签发可信通过记录，
模型提出的检查草案也必须通过宿主注册规则的校验。验证器异常会显式传播，不会被伪造为已通过的验收结论。

| 验收内容 | 能证明什么 |
| --- | --- |
| Schema、身份、权限、版本与哈希检查 | 协议和引用合法，不证明需求理解正确 |
| 实际测试、数据断言、命令和领域检查器 | 指定的可观察行为满足检查条件 |
| 独立模型或人工评审 | 按记录的评审依据判断语义、遗漏与质量，不能冒充确定性测试 |

验证器应直接核对原始需求和确定版本的产物，而不只读取执行者总结。
命令、环境、退出码、日志以及模型评审的类型与配置由宿主保存在 `detail/evidence` 等验收材料中；
插件校验其绑定与引用，不自动采集业务证据。子任务验收通过不能替代父任务的集成验收。

验证器应运行真实行为测试、比较实际产物或实施独立语义审查。仅校验 JSON 结构不能证明项目满足需求。
引擎不自动生成“总是通过”的业务验收器。示例里的 discussion_format 只检查发言形式，不代表工程交付通过。

### EO：评估—修正闭环

EO（Evaluator–Optimizer）可以通过 `runtime.strategy: eo` 选择，见 [EO 插件](../axc_agent_engine/plugins/general/reasoning/eo/README.zh-CN.md)。
任务模式的评估修正复用候选、独立验收和尝试预算，反馈同样可供其他循环模式使用，不增加另一套任务状态或重试配置。
EO 对话评估不替代任务验证器，也不改写契约 max_attempts。

每次尝试的受保护上下文包含 `evaluation_feedback`：按时间顺序保留同一任务此前已完成评估的候选、
attempt ID、候选哈希以及全部验收记录，包括通过项、失败项、`detail` 与证据引用。
首次尝试为空；执行异常或未完成评估不伪造成质量反馈。模型根据失败项、未完成需求及证据修正候选，
保留仍有效的工作，新候选仍须重新通过全部必需检查。

历史候选产物和验收证据的实际字节随 `inputs` 注入，并记入 `ContextManifest.input_artifacts`；
它们只是修正参考，不自动加入契约的 `inputs`，不授予重新提交旧尝试产物的权限。
新工作区仍从契约指定基线创建，不自动应用被拒绝的补丁；执行者可参考旧内容重新生成当前尝试的交付。
反馈受既有上下文保护和 `required_input_bytes` 预算约束，资源缺失、内容错误或超限直接报错，不省略证据或截断反馈。

宿主通过既有 `ExecutionPolicy(max_attempts=...)` 明确允许多次尝试。例如，提交允许最多三次尝试的契约后：

```python
record = await host.tasks.wait_task(task_id)
```

`wait_task` 会继续调度符合条件的 `ready` 尝试，直至终态或需要核对的阻塞状态；
`execute_task` 仍只推进一次尝试，验收拒绝时可返回 `ready`。后台 `run_workers` 同样复用持久待执行队列。
默认 `max_attempts=1` 不变。预算耗尽、取消、需求失效、验证器异常或待核对的外部效果都不会被 EO 绕过。
关闭并重建宿主后，反馈从任务存储和产物存储重新装配，不依赖旧会话或模型内存。

回归入口：[EO 宿主验收](../tests/acceptance/test_evaluator_optimizer.py)。受控模型根据真实反馈选择修正值，
文件、Git 工作区、SQLite 记录、宿主重建和资源释放均实际执行；这不代表真实模型的修正质量已验收。

### 编排与协作

`OrchestrationService(TaskRuntime)` 接受 `OrchestrationPlan`：必须指定独立的 integration_task_id，
且集成契约依赖全部计划成员并覆盖全部原始需求。工作 Agent 全部 accepted 也不等于集成任务 accepted。

任务模式 POR 的 por_first 使用 `DelegationBatch` 规划，再通过同一任务运行时执行和验收。
任务模式 auto 保持 ReAct 执行，不通过文本中的 goal/steps 猜测权威任务图。
普通对话的局部 POR 步骤仍是内部推理过程，不具有工程任务验收权。

MultiAgentSession 使用 `SessionConfig`、TaskRuntime 和宿主 `SessionTurn -> TaskSubmission` 工厂。
每次发言都通过任务验收；任何失败会显式传播，不会在错误后伪装成成功会话。
Supervisor 只接受 `SupervisorCommand`，禁止名称子串和轮询兜底。

## Git 工作区和集成

`WorkspaceProvider` 是宿主端口，Git worktree 是其中一个参考适配器；非 Git 业务可提供其他隔离实现。
需要工作区却没有提供者时明确失败，不退回多个任务共享写入目录。

```python
from axc_agent_engine.host import GitWorktreeProvider
from axc_agent_engine.host import WorkspaceSpec

provider = GitWorktreeProvider(repository_path, worktree_root, executor_factory)
# 注入 TaskResources(workspaces=provider, ...)
workspace = WorkspaceSpec(
    base_revision="完整的固定 commit hash",
    allowed_paths=("src", "tests"),
    apply_dependency_patches=True,  # 集成任务显式选择
)
```

`worktree_root` 必须在源仓库之外且已存在。每次尝试获得独立工作树；基准必须为固定 commit，不能用移动分支名。
依赖补丁按契约声明的顺序应用，冲突显式失败。执行结束导出包含二进制和未忽略新文件的 Git patch，
写入不可变产物后才提交候选。源仓库工作目录不会被改写。

内置文件写工具检查实际路径、符号链接逃逸和允许范围；导出时再次检查实际修改范围。
Git worktree 本身不是进程沙箱。shell/python/pip 必须使用宿主注入的 CommandExecutor；
仅限制 cwd 不代表效果隔离。`WorkspaceHandle.contains_effects` 默认 `False`，表示命令可能产生外部效果。
`GitWorktreeProvider(..., executor_factory=..., contains_effects=True)` 是宿主对执行器的明确保证：
所有命令效果都被限制在该尝试工作树内，不能影响外部路径、网络或其他外部系统。
声明为 True 必须配置 executor_factory；引擎不会从命令文本或 cwd 推测这种保证。
WebUI 当前仅限制 cwd 的 WorkspaceCommandExecutor 必须保持 False。
宿主编写的工具及其 capability/is_read_only 声明属于可信边界。

效果记录 `TaskEffect.boundary` 为 `workspace` 或 `external`，默认 `external`。内置
`file_write/file_edit/file_append` 在实际写入成功后，依据解析后的真实路径生成回执：
`ToolOutput.metadata.workspace_effect = {attempt_id, path}`，path 是实际目标相对于尝试工作树的路径。
预览不会生成该回执，模型参数、模型输出中的声明不参与分类。路径逃逸继续拒绝；符号链接指向
工作树内其他文件时记录实际目标。命令效果只认宿主的 contains_effects 声明，其他写工具保持 external。
已结算的效果范围和回执不可改写。超时、断连、异常及未确认效果仍须核对，不自动重试。

`AttemptRecord.workspace` 持久保存 root、base_revision、allowed_paths、contains_effects、导出的
`patch: ArtifactRef | null` 和 `release_status`。只有实际导出并存入产物仓库的 patch 才能登记，
验收拒绝时还会检查它是否包含在该次候选的 artifacts 中。ready 后重新执行会创建新的尝试工作树，
不会继续使用失败尝试的目录；旧补丁和独立验收记录仍保留。

宿主无须缓存运行时 WorkspaceHandle，可在任务结束或进程重启后调用：

```python
workspace = await tasks.release_workspace(task_id, attempt_id=attempt_id)
assert workspace.release_status == "released"
```

此接口只面向宿主，不是模型工具。引擎从当前 scope 的持久尝试恢复句柄，校验尝试已结束、
没有待核对效果、没有正在执行的尝试或核对运行，再调用注入的 `WorkspaceProvider.release(handle)`。
运行中的旧尝试不能释放；新尝试正在执行时，可以释放已结束且效果已结算的历史尝试工作树。
重启后必须注入对应的 provider；GitWorktreeProvider 还会验证目录与 scope/task/attempt 身份匹配。
恢复的释放句柄带原 lease 身份、路径范围和隔离声明，不创建 CommandExecutor。

释放采用持久预约：available → releasing → released，重复释放、并发释放、缺少 provider、
任务/尝试/工作区不存在以及上述状态不符均明确报错。provider 报错、释放中取消或进程崩溃不会伪装为成功，
记录保持 releasing，禁止自动重试；宿主须核实实际目录和 provider 状态后处理这次中断回收。
接口成功只删除尝试工作区，不删除不可变 patch、候选、验收记录，也不应用代码到源仓库。
有效任务产物没有 TTL 自动淘汰；当前没有自动 GC。存储容量不足时明确失败。

`GitWorktreeProvider.prepare` 为本次尝试独占创建工作区目录；路径已存在时直接报错，不复用或删除原目录。
Git 检出失败、检出期间取消或宿主 `executor_factory` 失败时，会回收本次尚未交付的目录与工作树登记，
再传播原始异常。取消 Git 时会收拢其子进程，包括检出过滤器；Git 遗留的 initializing 锁可在回滚中解除，
宿主显式设置的锁仍须宿主处理。若回滚失败，会明确抛出清理错误，并在异常上下文中保留原始异常；
宿主须根据错误中的工作区路径处理残留目录，不会收到成功的工作区句柄。

工作区提供者成功返回句柄后，任务运行时须先把它登记到任务存储，才执行依赖补丁集成或 Agent 工作。
登记事务失败时释放本次未登记的句柄；释放也失败时通过异常链保留提交错误。登记过程中取消会等待事务结论，
避免 SQLite 后台提交成功后误删已登记的目录。成功登记后的集成或执行失败保留工作区及已有证据，
由宿主按核对与 `release_workspace` 流程处理，不自动删除。

## 运行示例与适用范围

从仓库根目录运行：

```bash
.venv/bin/python -m examples.10_task_runtime.run
.venv/bin/pytest tests/tasks tests/plugins/test_collaboration_plugin.py tests/plugins/test_swarm_plugin.py
```

示例 10 使用 SQLite、文件产物存储和独立算术验收器。它通过公开 `host.tasks` 驱动真实 Agent，模型使用 `submit_task_result` 提交候选；不构造内部 TaskExecutor。命令行运行需宿主模型配置，`tests/docs` 使用受控模型实际运行同一链路，不能代替真实模型纠错能力或业务语义验收。

示例 11 的自定义工具在真实账本写入后抛 `ConnectionError`。自定义异常原样传播，持久记录保留 blocked/unknown；宿主捕获已知故障后调用 `recover_tasks()`，启动独立只读核对。恢复不抹掉原错误，也不重复未知写入。
讨论示例使用 `python -m examples.06_multi_agent.run_group_chat` 等模块入口，需要宿主模型环境变量。

本机多进程、故障注入和确定性模型替身验证的是协议与执行一致性；它们不等于真实模型项目质量基准，
也不等于生产跨机器部署验证。生产数据库、身份认证、外部效果查询、进程沙箱和业务验收由宿主接入。


## 存储读取与 POR 纠错

自定义 TaskStore 需要同时实现 `read(scope_id, operation)` 和 `transact(scope_id, operation)`。
只读事务不能写入；TaskTransaction 新增 `select_tasks(statuses, after="", limit=100)`，按 task_id
升序、排除 after、最多返回 limit 条记录。调度器使用状态分页查询，不再扫描全部历史任务。
SQLiteTaskStore.initialize 会幂等创建状态索引，原有持久数据无需重写。

任务模式 POR 将子任务的真实状态、验收证据保留在受保护上下文，再交给父任务的工具循环。
父任务可在权限和剩余预算内委派修正、等待结果、登记 `replace_failed_task`；未知写入必须先核对。
引擎不自动接受失败任务，不自动重试未知写入，也不放宽父任务的独立验收条件。

### 程序循环的工作区资源

CodeAct/PTC 通过 `runtime.strategy` 选择。宿主为普通对话挂载 program.executor；任务另从 `WorkspaceHandle.program_executor` 取得每次尝试的执行器。Git 工作区提供者接受 `program_executor_factory(contract, root)` 显式创建该资源，缺失时任务策略拒绝程序工具，不使用全局执行器降级。工作区拥有者负责隔离和资源生命周期。`contains_effects` 只有在宿主真实限制程序所有副作用时才能设为 true；默认 false，本地进程执行器不提供这种隔离保证。

程序外层与 SDK 子工具分别记录写入意图和回执。程序取消、没有确定回执或供应方故障继续遵守未知效果核对，不自动重放整个程序。任务提交工具保留直接调用入口，成功提交后停止运行，不能由程序返回文本代替独立验收。

根任务自身未知写入的即时核对不按异常类别筛选：TimeoutError、OSError 和其他执行异常与任务协议异常一致，在持久进入 blocked 后立即按既有规则核对一次。同一 blocked 转换不因后续 recover_tasks 重复核对。主动取消仍不额外启动模型；核对本身失败也明确报告，不把异常转成验收未通过。

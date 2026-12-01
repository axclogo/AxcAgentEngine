# A2A 任务内核重建设计与实施计划

状态：本地任务内核已实现；后续加入了受保护协议上下文、标准产物引用、工具提交、有界纠错及证据驱动核对。
已执行确定性检查及有限的真实模型烟测；没有通用项目质量或生产跨机器部署结论。

创建日期：2026-11-27。文档对照当前代码修订：2026-11-30。

本设计重建 AxcAgentEngine 的跨 Agent 任务执行层，解决需求在委派中失真、结果在交接中丢失、
执行状态与真实结果不一致的问题。采用版本化需求、严格任务契约、统一状态机、不可变产物和独立验收。
用户已明确要求不保留兼容层；允许调整公共接口、删除旧协议和重写编排实现。

本文同时保存设计依据和实际实施记录；最终公共用法见 [docs/TASK_RUNTIME.md](docs/TASK_RUNTIME.md)。
下文接口与恢复语义按当前实现修订；有日期的实施/复审记录保留历史事实，不代表最新检查已重跑。
2026-11-30 的有限真实模型烟测范围见 [发布检查清单](docs/RELEASE_CHECKLIST.md)；跨机器部署仍未验证。
此处 A2A 指引擎内的 Agent 间协作机制；本期不以实现外部标准 A2A 网络协议作为交付目标。

## 项目规范与实施约束

本设计遵循 [ENGINE_DEVELOPMENT_RULES.md](ENGINE_DEVELOPMENT_RULES.md)、
[CONTRIBUTING.md](CONTRIBUTING.md) 及现有模块边界测试。
涉及执行权限、工作区、持久化的实现同时遵循 [SECURITY.md](SECURITY.md) 和
[安全模型](docs/SECURITY_MODEL.md)。

| 项目要求 | 本次实施约束 |
| --- | --- |
| 不引入废弃、临时、重复代码 | 最终删除旧委派协议和重复状态管理，不发布双轨实现 |
| 不为致命错误做兜底 | 配置、资源、协议、插件 hook、持久化失败显式上报，停止受影响流程 |
| 宿主与引擎边界明确 | 宿主持有存储、模型、外部客户端和工作区资源，引擎要求并注入资源 |
| 官方插件保持轻量 | 插件只提供工具和策略，不自行创建数据库、消息客户端或网络服务 |
| YAML 只声明配置 | YAML 不包含运行对象、资源实例或伪装成注入的字符串路径 |
| 异步 IO | 模型、存储、网络和文件适配器提供异步入口，阻塞操作不能阻塞事件循环 |
| Python 编码规则 | Python 3.11+、完整类型、Tab 缩进、每行不超过 120 字符 |
| 小函数和明确参数 | 函数不超过 50 行，参数不超过 5 个；复杂输入使用有业务含义的对象 |
| 具体异常类型 | 不通过宽泛异常捕获吞掉失败或继续错误流程 |
| 注释英中双语 | 只解释必要的设计意图、边界和非显然逻辑 |
| 修复必须补测试 | 已复现问题先固化回归场景，再实施修复并验证新行为 |

重试、候选结果修订、独立分支继续运行必须是契约中明确声明的策略。
这些策略不能掩盖配置错误、协议违例、缺失资源或损坏的持久状态。
记录失败状态属于错误处理，不等于允许流程自动继续。

现有工作区存在插件声明、策略和文档等未提交改动。实施前重新检查实际基线，不覆盖、回退或
提交无关改动。本文引用的代码路径是评估时的定位依据，重构后应更新相关架构文档。

## 目标与交付边界

### 必须解决的问题

1. 下游只收到上游重新描述的子任务，无法核对原始要求。
2. 约束在摘要、重规划和多次委派后被遗漏，且系统不报告。
3. 子 Agent 已产生结构化结果或产物，上层只收到字符串总结。
4. 取消、超时、任务失败、流程结束和验收成功被混为一谈。
5. 重复投递、进程退出和恢复造成重复执行或错误结果覆盖。
6. 子任务各自成功但集成结果不满足项目要求。

### 本期交付

- 统一任务模型、生命周期、严格协议和类型化错误。
- 原始需求版本、约束继承、依赖关系和任务覆盖记录。
- 持久任务调度、领取、续租、取消、去重、恢复和结果核对。
- 确定的上下文组装及实际输入清单。
- 不可变产物、结构化结果、隔离工作区接口和代码集成参考流程。
- 独立验收、父子任务聚合和整体结果验收。
- 迁移 collaboration、swarm、POR、supervisor 和相关 sidecar 入口。
- 内存测试实现、显式注入的 SQLite 任务存储及文件产物参考实现。
- 故障注入、端到端测试、示例、公开接口文档和旧实现清理。

### 本期不包含的部署工作

- 生产 PostgreSQL、Redis、Kafka 等设施的接入与运维。
- 跨机器集群部署和第三方 Agent 网络互通。
- 外部标准 A2A 协议的网络服务和认证设施。
- 为未提供的宿主业务自动制定全部验收规则。

内核定义可扩展的宿主接口和一致性测试；本期通过本机多进程和重启测试验证参考实现。
本机多进程测试通过不代表已经完成跨机器部署验证。

## 现状与验证记录

### 改造前评估（2026-11-27 历史记录）

2026-11-27 对当时工作区运行以下相关测试，结果为 **117 passed in 2.64s**。
以下是历史命令，其中 dispatcher 生命周期用例已删除，不能作为当前可执行测试清单：

```bash
.venv/bin/python -m pytest -q \
  tests/core/test_dispatcher_architecture.py \
  tests/engine/test_engine_dispatcher_lifecycle.py \
  tests/plugins/test_collaboration_plugin.py \
  tests/plugins/test_swarm_plugin.py \
  tests/sidecar/test_multi_agent_session.py \
  tests/sidecar/test_multi_agent_modes.py \
  tests/sidecar/test_orchestration_service.py \
  tests/runtime/test_run_control.py
```

另使用模拟 Agent、真实 dispatcher 或最小调度替身完成下面 9 个针对性复现，无真实模型调用。
下面保留改造前的观察；新实现的回归映射与实际检查结果见文末，不能把旧基线当作新实现结果。

| 编号 | 触发场景 | 观察结果 | 新设计要求 |
| --- | --- | --- | --- |
| F01 | 启动 consumer 后立即发送请求 | 未订阅时请求丢失，最终超时 | 提交先落库，执行有就绪与领取边界 |
| F02 | 子 Agent 只返回 cancelled 终止事件 | 上层收到空内容普通 reply | 完整保留终止状态，不转换为成功 |
| F03 | 调用方超时后释放子任务等待条件 | 子任务仍执行模拟写入 | 等待超时与执行取消分开，副作用可核对 |
| F04 | 同一 message_id 发送两次 | 执行两次 | 持久去重与执行所有权 |
| F05 | done 事件携带结构化结果和产物 metadata | 回复仅保留请求 metadata | 结果与产物作为正式协议对象传递 |
| F06 | 编排内 worker 执行失败 | 外层任务仍 completed | 会话停止与任务验收分开 |
| F07 | 主管说不要分给 alpha，让 beta 执行 | 实际选中 alpha | 指派只接受结构化命令 |
| F08 | A 等 B，B 再请求 A | A 的串行 consumer 无法响应，内层超时 | 独立任务调度、依赖环与资源等待检查 |
| F09 | Swarm 一项完成，另一项导致总超时 | 两项都报告 cancelled | 逐项保存事实，禁止整体覆盖已完成结果 |

### 代码依据

| 路径 | 评估发现 |
| --- | --- |
| `core/dispatcher.py`（现已删除） | 字符串信封、临时请求等待、串行 consumer、终止状态映射和结果 metadata 丢失 |
| [in_memory.py](axc_agent_engine/storage/in_memory.py) | 发布只发给当前订阅者，不保留未被接收的任务消息 |
| [collaboration](axc_agent_engine/plugins/builtin/collaboration/plugin.py) | 委派主体为 agent_name 与 message，无必须的需求及验收引用 |
| [swarm](axc_agent_engine/plugins/builtin/swarm/plugin.py) | 子输入为 description，总目标放在 metadata，总超时覆盖各项状态 |
| [supervisor](axc_agent_engine/sidecar/multi_agent/scheduler/supervisor.py) | 文本解析和名称子串匹配，失败后轮询 |
| [多 Agent 会话](axc_agent_engine/sidecar/multi_agent/session.py) | 主题与最近消息组装上下文，错误事件后继续会话 |
| [编排服务](axc_agent_engine/sidecar/orchestration/service.py) | 独立内存任务仓储，会话流结束即标为 completed |
| [POR 执行器](axc_agent_engine/planning/por_runner.py) | 隔离步骤使用新消息容器，依靠步骤文本和局部结果传递任务 |
| [POR observer](axc_agent_engine/planning/observer.py) | 通过结果文字和模型判断完成，缺少产物级验收 |
| [压缩插件](axc_agent_engine/plugins/builtin/compress/plugin.py) | durable 结果为有限历史列表，不能承担完整需求账本 |
| [工具参数校验](axc_agent_engine/tools/executor.py) | 主要校验顶层字段，不能充当完整嵌套任务契约校验器 |
| [输出格式校验](axc_agent_engine/plugins/builtin/output_format/support/service.py) | 缺少 jsonschema 时存在简化校验分支 |

项目已有父子 run 取消传播、checkpoint、工具写入结算和部分 durable 结果机制，应整合复用。
现有 dispatcher 等待超时没有形成完整的取消与结果核对协议，不能把这一点表述为项目完全没有取消能力。

## 核心不变量

| 编号 | 不变量 |
| --- | --- |
| I01 | 每个可执行任务关联不可变任务契约和确定版本的原始需求 |
| I02 | 子任务不能静默删减或放宽适用的继承约束 |
| I03 | 配置、协议和缺失资源错误不得被解释成可执行默认值 |
| I04 | 一次运行结束只能产生运行结果或候选提交，不能直接让任务 accepted |
| I05 | 接受结果必须有匹配需求、契约和产物版本的验收记录 |
| I06 | 相同逻辑提交的重复投递不能产生多个逻辑任务或重复提交状态 |
| I07 | 状态变更必须满足预期版本和执行所有权，过期执行者不能覆盖新状态 |
| I08 | 等待超时、执行取消、外部副作用是否发生分别记录 |
| I09 | 结果未知的非幂等写入必须核对后才能重试 |
| I10 | 产物一经发布不得原地修改，验收不能引用可变内容 |
| I11 | 已完成子项不能被批次超时或其他子项失败改写成未执行 |
| I12 | 所有工程协作入口共用任务内核，不能旁路验收或状态机 |
| I13 | 压缩与插件变换不能删除、覆盖或提升必要需求和约束的权限来源 |
| I14 | 父任务接受结果必须满足必要依赖和集成验收 |
| I15 | 无权访问的需求、任务、产物与事件不能通过 Agent 委派越权读取 |

结构校验、哈希和覆盖关系不能证明自然语言理解正确。
引擎负责可追溯与强制检查；行为验收和语义评审负责发现实现偏差。

## 总体架构

```mermaid
flowchart TD
    Source[用户或宿主输入] --> Requirements[需求版本库]
    Requirements --> Planner[规划与任务拆分]
    Planner --> Contract[任务契约校验]
    Contract --> Runtime[统一 TaskRuntime]
    Runtime --> Context[上下文组装与清单]
    Context --> Agent[Agent 执行器]
    Agent --> Result[候选结果与不可变产物]
    Result --> Verify[独立验收]
    Requirements --> Verify
    Verify -->|通过| Accepted[接受结果]
    Verify -->|允许修订| Runtime
    Runtime <--> Store[事务任务存储与事件记录]
```

### 逻辑模块

新增 `axc_agent_engine/tasks/`，按以下职责实现。目录和文件数量服从实际复杂度，不为每个概念创建空层。

| 模块 | 职责 |
| --- | --- |
| contracts | 严格数据模型、协议版本、错误结构、序列化 |
| requirements | 原文与版本、约束、覆盖关系、需求变更影响 |
| runtime | 任务生命周期、结果提交、取消、恢复和聚合 |
| runtime / service / lifecycle | 依赖、领取、并发配额、租约、任务等待与恢复；不另造重复 scheduler |
| context | 必要输入组装、预算检查、上下文来源记录 |
| verification | 证据解析、验收调用、通过与拒绝记录 |
| ports | 存储、产物、工作区、验证器等宿主接口 |

### 依赖方向

- contracts 和 ports 不依赖具体数据库、消息客户端、Agent 实例或规划框架。
- runtime 使用宿主接口与执行适配器，不导入具体插件实现。
- 单 Agent executor 通过注入的任务服务参与执行，不反向控制任务持久化实现。
- collaboration、swarm 和 POR 通过统一任务服务提交与观察工作。
- 核心 ReAct 循环继续不依赖 planning、workflow 或具体任务调度实现。
- 参考存储实现放在 storage 适配层，插件不负责资源创建和生命周期。

任务内核不通过反射查找可选方法或 metadata 暗约定来模拟正式接口。
必需能力由 Protocol 与启动校验明确约束。

## 数据模型与身份

所有已提交契约、需求版本、结果和验收记录均不可变。
任务当前状态可以变化，但只能通过受校验的事务操作改变。

| 对象 | 必需内容 |
| --- | --- |
| RequirementRevision | scope_id、requirement_id、revision、source_text、constraints、unresolved |
| TaskContract | scope/task/agent、objective、需求版本、父 task/attempt、输入、依赖、约束、Schema、checks、policy、workspace |
| TaskRecord | contract（含 task_id、父身份）、status、state_version、attempts、reason、cancellation_requested、reconciliation_runs |
| AttemptRecord | attempt_id、run_id、worker_id、fence、lease_until、status、settlement、reconciliation_required、manifest、proposed_result、result、verifications、effects、workspace、error、result_submissions、branch_replacements、reconciliation |
| ContextManifest | task_id、attempt_id、contract_hash、requirements、input_artifacts、dependency_contexts（哈希）、prompt_hash、prompt_bytes、builder_version |
| TaskResult | task_id、attempt_id、contract_hash、output、artifacts、completed_requirements、unfulfilled_requirements |
| VerificationRecord | check_id、verifier_id、contract_hash、result_hash、passed、evidence（产物引用）、detail |
| BranchReplacement | 失败与替代 task/attempt、替代结果哈希、需求版本、reason、created_at；追加后不可改写 |
| TaskEvent | event_id、task_id、sequence、state_version、status、reason、created_at、reconciliation_run_id；事件对应状态快照版本 |

### 身份语义

| 身份 | 含义 |
| --- | --- |
| scope_id | 由宿主可信身份解析得到的隔离范围 |
| task_id | 一件持续跟踪的逻辑工作 |
| attempt_id | 一次实际执行尝试；修订或重试产生新 ID |
| run_id | 底层单 Agent 执行，与 checkpoint 对应 |
| idempotency_key | 调用方对同一逻辑命令的稳定标识，限定在 scope 与操作范围内 |
| session_id | 会话历史作用域，不充当任务、消息或执行身份 |

同一幂等键与相同规范化请求返回同一逻辑结果；同一键对应不同请求必须报冲突。
去重记录的生命周期不能短于允许重放的任务或命令生命周期。

每次任务尝试使用独立 session/run。租约到期后旧尝试进入结果未知，模型或宿主按核对规则确认后才允许新尝试。
本期不自动恢复旧 Agent checkpoint；任务模式 POR 收到旧执行状态直接报 outcome_unknown。
允许显式引用先前结果，但不能因为 Agent 名称相同自动继承另一个任务的历史。

### 协议规则

- 使用严格类型、显式协议版本和有区分字段的命令类型。
- 未知字段、非法枚举、错误类型和不支持的版本直接拒绝。
- 业务输出 Schema 使用完整验证，缺少验证依赖时启动失败，不做简化验证。
- metadata 只容纳非权威扩展信息，不能承载隐藏的任务状态、权限或验收通过标记。
- 协议对象必须可序列化；队列、回调、模型客户端等运行对象不能进入消息或存储。
- 拒绝 Schema 不支持的引用方式，不能在验证时自动联网加载不受控 Schema。
- 状态和产物引用由运行时验证，模型写出的同名字段不自动取得可信身份。

## 需求版本与约束继承

### 从原文建立需求

先不可变保存输入原文，再让规划器提出结构化解释。
每个需求项保留 `source_text`，局部目标保存在契约 `objective`，不能代替原文。
原始需求和 `unresolved` 由宿主维护；内核没有模型假设自动解析或独立“假设记录”协议。

普通实现选择不必反复询问用户。影响目标、范围、对外行为或验收标准的歧义必须进入待决项，
由有权限的宿主或用户解决；执行 Agent 无权把自己的猜测转换成原始需求。

### 委派校验

1. 验证原始需求、输入和规则引用存在且可访问。
2. 验证每个必须实现的需求有任务归属和验收映射。
3. 将全局约束与适用的父任务约束直接附加到子契约。
4. 验证子契约不能放宽修改范围、权限或验收要求。
5. 验证依赖不存在环；上游输出满足其 Schema，原样进入下游上下文，跨任务业务匹配由验收器检查。
6. 代码任务各自使用独立工作区；集成时按显式依赖顺序应用补丁，冲突明确失败。

结构化约束目前有 semantic、allowed_paths、forbidden_capabilities；API 兼容等业务语义由宿主验证器检查。
引擎不声称能机械比较任意自然语言约束的强弱。
无法机械判断的修改需要宿主提供语义验收；内核不会自动发起能理解任意冲突的评审。结构通过不能替代该判断。

### 变更传播

需求变更必须携带 `expected_revision`，并在提交时产生新 revision。
系统沿需求引用和依赖图计算受影响任务，保守处理无法确定影响的范围。

| 任务情况 | 处理 |
| --- | --- |
| 尚未执行 | 受影响旧任务进入 superseded；新契约由宿主显式提交，不自动创建 |
| 正在运行 | 持久请求取消；旧版本不能继续提交为当前有效结果 |
| 已提交或验收中 | 旧版本验证不能直接用于新版本 |
| 已接受 | 保留历史接受事实；新版本的满足情况重新计算 |

已 accepted 的历史记录不改写成失败。
换版使旧结果失去当前交付资格；宿主负责提交引用新版本的契约。旧产物复用仍须满足输入权限及独立验收，不自动复制到新任务。

## 上下文组装与压缩边界

ContextBuilder 每次生成确定的任务输入，包含 `contract`、`requirements`、`inputs`、`dependencies` 和 `protocol`。
原始需求保留原文和版本；未决需求阻止执行，不把假设转换为授权。
`DependencyContext` 同时保留权威 status、候选、独立验收、身份/版本/哈希、产物引用和分支处置，
不向模型投影 worker、lease 或内部工作区根路径。任务观测另外保留失败和核对状态。

ContextManifest 记录确切来源、输入产物引用、依赖上下文哈希和编码后 prompt 的字节数与哈希。
`prompt_hash` 是审计字段，不参与契约 digest；哈希证明输入身份，不证明模型理解。
输入及验收证据产物按完整字节读取，以 Base64 放入输入。

必要输入与普通讨论分别处理。`ToolOutput.context_records` 保护发布引用及任务观测，不能依赖模型摘要
或有限 durable 列表恰好保留。重复内容使用可逆引用/重复文本编码；不是语义摘要或 ID 补全。
所有插件变换之后、实际模型调用之前再次检查必要输入和工具证据。

`required_input_bytes` 限制必要协议的 UTF-8 字节，模型估算输入预算另行计算并包含工具 Schema。
超限明确报错，不能静默裁剪、丢验收证据或增大预算；本期没有自动分页或任务分片器。
当前字段、标准 ArtifactRef Schema 引用和压缩边界详见 [任务运行时](docs/TASK_RUNTIME.md)。

## 任务状态与运行结果

### 主流程

```text
DRAFT → READY → RUNNING → SUBMITTED → VERIFYING → ACCEPTED
```

| 状态 | 含义与进入条件 |
| --- | --- |
| DRAFT | 契约尚未具备执行条件，不可领取 |
| READY | 契约有效、必要输入及资源可用、依赖满足，可以领取 |
| RUNNING | 已取得执行所有权，有有效尝试与租约 |
| SUBMITTED | 已持久保存候选结果和产物引用 |
| VERIFYING | 验收器正在检查特定候选结果 |
| ACCEPTED | 必需验收通过，结果满足绑定版本的契约 |
| BLOCKED | 缺信息、依赖、资源状态恢复或等待副作用核对；必须记录原因和恢复条件 |
| FAILED | 已确定失败且当前契约策略不再允许推进 |
| CANCEL_REQUESTED | 取消已受理，尚未确认执行停止及写入结算 |
| CANCELLED | 执行已停止，副作用已确认或按明确补偿策略处理 |
| SUPERSEDED | 尚未接受的任务被新契约替代，旧执行者已停止或被隔离 |

资源配置缺失在提交或启动时直接报错，不创建一个假装可恢复的正常任务。
运行中外部设施失效须记录失败或带明确恢复条件的阻塞，不能自动换成其他设施。

### 转换规则

- 只有持有有效 lease 和 fencing token 的执行者可以提交当前尝试结果。
- SUBMITTED 只表示候选结果已提交，不代表业务成功。
- 验收通过才能 VERIFYING → ACCEPTED；模型的 done 事件不能直接触发此转换。
- 验收拒绝保留记录；契约允许修订时回到 READY 并产生新尝试，否则 FAILED。
- BLOCKED 解除时重新验证契约、依赖和输入版本，通过后进入对应合法状态。
- CANCEL_REQUESTED 在停止或写入结果未知时不能进入 CANCELLED。
- ACCEPTED、FAILED、CANCELLED、SUPERSEDED 为终态，后续动作创建新任务或替代关系。
- 终态之间不能随通知顺序覆盖；并发接受和取消通过版本条件决定胜者，另一方收到明确冲突。
- 任务取消不等于已经发生的外部操作被撤销，结算记录必须保留实际效果。

### 尝试与副作用

AttemptRecord 分开记录执行状态、候选提交和副作用结算状态。
执行可以 finished、failed、cancelled 或 interrupted；结算可以 known 或 outcome_unknown。
只有终止且结算明确的尝试，才能按对应策略释放任务进入后续阶段。
缺少合法终止事件视为协议错误，不能默认当作空字符串成功。

## 调度 并发与父子任务

宿主显式 execute/wait，或启动 serve 轮询持久任务；没有 consumer 命令订阅循环。
当前提供引擎、Agent、任务执行并发限制及工具并发限制，没有单独的验收器配额池。

- 同一个 Agent 可以执行多个独立任务，各任务隔离可变运行状态和会话。
- 同一逻辑任务一次只允许一个有效执行所有者。
- 父任务等待子任务时释放执行配额，正常继续时重新领取；会话互斥保持。重启按任务恢复/核对规则处理，不恢复旧等待协程。
- 区分 Agent 调用链和任务依赖图：A→B→A 可以是不同任务，但任务依赖环必须拒绝。
- 除检测依赖环，还要防止会话锁与并发配额造成等待死锁。
- 契约限制 max_depth、max_children、max_total_tasks、max_attempts、max_result_submissions 等；子任务不能扩张继承限制。没有跨任务 token 或费用预算账本。

Swarm 使用同一任务存储批量提交子契约，结果逐项持久化。
当前没有可选依赖或 best-effort 接受策略：所有声明依赖都须 accepted。当前尝试的子任务也须 accepted，
或有合法 `BranchReplacement` 显式处置失败/取消分支。部分执行结果保留，不能被汇总为整体成功。

主管通过严格的 delegate 命令选择 Agent，不能从描述中推断执行人。
Agent 的任务能力由宿主注册，模型可以提出选择，但运行时检查目标、权限和可用能力。

## 持久化 投递与恢复

### 事务存储

TaskStore 同时负责需求版本、契约、任务、尝试、验收元数据与事件的事务边界；当前无待发送通知表。
内部可以拆表，不能把需要原子的写入拆成多个互不协调的资源。
使用当前状态记录加追加事件记录；本期不要求所有读取都从完整事件流重新计算。

关键事务包括：

| 操作 | 必须原子完成的内容 |
| --- | --- |
| 提交任务 | 幂等检查、契约引用检查、任务创建和事件记录 |
| 领取任务 | READY 条件、状态版本、所有者、租约及 fencing token |
| 提交结果 | 所有权检查、候选结果记录、状态变更和事件 |
| 接受结果 | 需求适用版本、产物引用、验收记录、任务状态 |
| 需求变更 | 预期版本检查、新版本保存、受影响任务取消/替代及对应任务事件 |
| 取消 | 预期状态检查、取消请求、后代传播和事件；本机中断在事务提交后发出 |

接口使用有类型的命令对象和明确操作，不提供任意 SQL、任意状态覆盖或通用 metadata patch。
参考实现在需求变更事务内同步计算影响并使旧任务失效；没有后台异步影响分析服务。

### 产物与 checkpoint 跨存储边界

产物先写为完整不可变对象并获得可读取引用，再提交 TaskStore 中的候选结果。
若任务事务失败，产物可能成为孤儿；当前实现保留对象，不自动回收。宿主负责保留期与引用安全的清理。
缺失或哈希不符的产物使验收失败。

CheckpointStore 保留运行现场，TaskStore 保留任务事实，两者不假装属于同一原子事务。
任务恢复不自动重放 checkpoint。到期租约与中断写入先进入 BLOCKED/outcome_unknown，按证据核对或宿主 resolve 后才能新建尝试。
完成状态、模型调用、工具调用不因恢复而被无条件重新执行。

### 投递与事件

- 使用至少一次投递的处理模型，不能承诺任意外部操作严格执行一次。
- 本期没有网络消息队列或 outbox；持久 READY 记录就是队列，TaskRuntime.serve 显式轮询。
- 提交按 scope + idempotency_key 去重，领取使用状态版本 CAS 与租约；竞争失败读取真实状态。
- 事件有单任务递增 sequence，events(after_sequence=...) 支持游标续读，不提供推送订阅接口。
- 等待通知只是优化，查询和恢复依赖持久状态，不能依赖临时 pub/sub 消息仍在内存。
- 不保证全系统事件总排序；需要的顺序通过任务版本和显式依赖表达。
- 提交完成即可退出调用方，执行进程稍后启动仍能发现任务，不依赖 consumer 订阅顺序。

### 租约与执行所有权

领取通过存储的条件更新竞争，每次所有权更换得到更高 fencing token。
续租、结果提交、验收写入都检查有效所有权，旧 worker 的迟到回复不能覆盖新状态。
租约判断使用事务提供的时间：SQLite 适配器在事务内取执行进程的 `time.time()`，
内存适配器可注入时钟。这不是独立数据库服务器时钟，也不构成跨机器时钟一致性的保证。

租约过期可以禁止旧执行者提交任务结果，但不能自动阻止其已经发出的外部请求。
需要阻止旧写入的资源适配器必须实际验证 fencing token；不支持时采用隔离工作区、
稳定幂等键或结果核对，不把内核检查夸大为外部副作用保证。

## 取消 重试与结果核对

明确区分三个时间限制：调用方等待期限、任务执行截止时间、单工具调用超时。
等待超时返回当前任务快照，不自动把任务标成失败或取消。
执行截止时间触发契约声明的停止流程；工具超时同时记录是否可能已发生副作用。

取消流程：

1. 持久化取消请求并关闭新的子任务和写操作入口。
2. 通知当前执行者及受传播策略约束的子任务。
3. 等待执行停止回执，检查正在执行的外部操作。
4. 记录已发生效果、未发生效果或未知效果。
5. 全部结算后进入 CANCELLED；未知效果进入 BLOCKED 并保留取消请求。

RunControl 继续处理本进程中断，但不承担跨进程的持久取消事实。
不能把取消等待 future 或本地协程当作外部命令已停止的证明。

沿用工具声明中的只读/写入分类；写入前登记 TaskEffect，成功确认后记录 known，异常或中断记录未知。
本期不增加自动查询外部效果或自动幂等重试机制；具体业务幂等键和核对方法由宿主资源负责。
普通 shell 工具不被假定为可安全重试。
结果未知时，上级 Agent 先调用只读工具核实，再通过 `reconcile_task` 提交逐项效果及证据，按宿主 HITL 策略审批。
根任务自身未知写入只允许一次独立只读核对运行；无结论保持阻塞。宿主 `resolve` 保持独立入口，模型不调用它。
只读证据日志与任务版本分离，核对结果不可变；具体字段、权限和重启规则见 [任务运行时](docs/TASK_RUNTIME.md#模型核对未知写入)。

配置、缺失资源、权限、租约及存储错误不会被自动修补。无副作用的非法提案在工具边界返回可纠正错误；
`submit_task_result` 在 max_result_submissions 内允许同一尝试修正，超限明确失败。
这与新 attempt 重试不同：无写入副作用的验收拒绝可按 max_attempts 再执行；有写入时须先核对。

## 产物 工作区与结果协议

### 不可变产物

ArtifactRef 的八个字段全部必填：protocol_version、scope_id、artifact_id、content_hash、media_type、size、
producer_task_id、producer_attempt_id。工具返回、候选 Schema 与依赖引用一致；输出 Schema 可使用标准
`#/$defs/ArtifactRef`，提交时固定定义后再计算契约 digest。
任务引用同时记录所依据的需求版本。
产物写入完成后只允许创建新版本，不能修改已发布对象的内容。

用于验收的文件引用必须指向快照内容，不只指向一个可变绝对路径。
大小采用字节计数；中文 UTF-8 和二进制内容纳入测试。本期产物接口为完整对象读取，没有分页接口。
结果的结构化字段直接传递，LLM 展示文字是派生视图，不再从展示文字反向提取权威结果。

有效任务引用的需求、产物和证据不能因普通缓存 TTL 消失。
参考实现不设 TTL、不自动淘汰或 GC；内存产物容量用尽直接报错，文件存储的配额由宿主管理。
宿主后续实现删除/GC 时必须检查引用、保留策略和作用域，不能使有效引用失效。

### 工作区隔离

WorkspaceProvider 由宿主提供，负责从确定版本准备隔离工作区、导出变更产物和清理。
代码协作参考实现可以使用 Git worktree，但不把 Git 限定为所有业务的必需依赖。
无 Git 项目由宿主提供其他隔离实现，资源缺失时不退回多人共享写入目录。

每个可写任务声明 base_revision 和允许修改范围，执行后提交 patch 或快照。
集成任务合并已接受的变更，处理冲突并形成新的确定版本，再执行整体验收。
执行者无权通过路径逃逸修改其他工作区；范围校验应落实到文件与命令执行边界。

## 验收机制

### 验收层次

| 层次 | 方法 | 结论范围 |
| --- | --- | --- |
| 协议 | Schema、引用、权限、版本、哈希检查 | 结构和引用合法 |
| 行为 | 测试、数据断言、命令与领域检查器 | 指定行为条件通过 |
| 语义 | 独立模型评审或人工评审 | 对照原始要求判断遗漏与质量 |

当前契约 checks 全部是必需检查，没有“仅供参考”标记。缺少检查会拒绝契约；候选验收失败按状态机处理，
不自动接受，有写入或不确定效果时进入 blocked 并要求核对。
模型评审必须记录其类型、配置和依据，不能标为确定性测试结论。

### 证据要求

- 验收者直接读取原始需求和确定版本产物，不只读取执行者总结。
- 执行者不能修改必须通过的验收规则，也不能自己签发可信通过记录。
- 代码检查由宿主在 detail/evidence 中提供命令、环境、退出码和日志等依据；内核不自动采集这些字段。
  内核验证 check/verifier 身份、契约/候选哈希、passed 和证据引用。
- 外部测试和模型评审自身失败要独立记录，不能混淆成被测实现通过或失败。
- 行为用例必须验证可观察结果，避免完全照抄实现而形成自证。
- 子任务通过后，父任务仍检查接口一致性、依赖和集成行为。
- 所有证据绑定契约版本与产物身份，旧版本证据不能自动复用。

VerifierRegistry 由宿主用 `register(id, callable, *, description, rule_schema)` 注册可信验证器。
委派 Schema 公开实际 ID 及各规则 Schema，未知 ID 或非法 rule 在写入前拒绝；契约只能引用已注册规则。
LLM 可以提出验收草案，但不能自行降低规则或把自己的声明当作验证器执行结果。

## 公共接口与 Agent 工具

以下为已实现接口摘要；准确参数和可运行示例见 docs/TASK_RUNTIME.md。
复杂调用统一接收命令对象，遵守项目函数参数数量要求。

| 宿主接口 | 语义 |
| --- | --- |
| engine.requirements.create | 保存原文与首个需求版本 |
| engine.requirements.revise | 按 expected_revision 提交变更 |
| engine.tasks.submit | 按幂等键提交经过校验的任务契约 |
| engine.tasks.get | 读取当前状态、版本、候选和验收摘要 |
| engine.tasks.events | 按 after_sequence 游标读取有序任务事件 |
| engine.tasks.cancel | 受理取消请求，返回当前状态，不承诺立即停止 |
| engine.tasks.resolve | 宿主确认副作用后选择 safe_to_retry / stop_with_known_effects |
| engine.tasks.execute / wait / serve | 显式执行、限时等待、持久任务轮询服务 |
| engine.tasks.submit_many / execute_many | 原子提交 DAG 和并发执行 |

| Agent 操作 | 权限与效果 |
| --- | --- |
| delegate_task | 提出或提交子契约，运行时注入父任务与身份并检查继承 |
| inspect_task | 在允许范围内读取任务及必要结果 |
| delegate_tasks | 原子提交一批子契约（swarm 插件） |
| wait_task / cancel_task | 等待真实状态 / 按版本请求取消 |
| publish_task_artifact | 当前有效尝试发布不可变 UTF-8 产物 |
| reconcile_task | 在当前后代权限内提交真实只读证据与逐项效果核对，按 HITL 策略审批 |
| agent_list | 列出插件策略允许的执行 Agent |
| submit_task_result | 任务绑定时由内核注入；严格提交候选，有界纠错，成功结束模型循环 |
| replace_failed_task | 任务绑定时由内核注入；记录当前父尝试内失败/取消子任务的合法替代 |

模型候选只通过 `submit_task_result` 提交，不解析终止文本或 metadata.task_result。
提交成功只保存候选，不赋予模型确认 accepted 的权限；可信宿主 TaskExecutor 端口返回类型化 TaskResult。
澄清和需求变更目前由宿主读写 RequirementRevision.unresolved/revise；不提供自动澄清对话工具。

主机身份、租户、父任务、有效 attempt、fencing token 由可信运行时注入。
即使模型输出相同字段也不能覆盖可信值。
下游权限不得超出宿主授权的委派范围；有意授予特定 worker 的额外能力必须来自显式宿主策略。

协议错误区分：invalid_contract、missing_reference、revision_conflict、
ownership_conflict、dependency_cycle、required_input_overflow、verification_rejected、outcome_unknown。
另有 no_result_submitted 和 result_submission_limit。TaskError 带错误类别与 retryable=False；
未知版本和非法字段严格拒绝。明确的可纠正提案错误通过 CorrectableTaskError / 参数校验错误反馈，
不会放宽 Schema，也不通过字符串猜测恢复策略。

## 宿主资源与参考实现

| 资源 | 内核要求 | 本期参考实现 |
| --- | --- | --- |
| TaskStore | 事务、条件更新、租约、去重、任务与事件查询 | 内存测试版与 SQLite 版 |
| TaskArtifactStore | 不可变写入、读取、哈希和引用生命周期；不同于通用工具 ArtifactStore | 内存测试版与文件版 |
| CheckpointStore | 单 Agent 运行快照 | 保留现有接口；任务恢复不自动重放旧快照 |
| WorkspaceProvider | 隔离准备、变更导出、基准版本与清理 | 代码协作参考实现 |
| VerifierRegistry | 注册与调用可信规则 | 确定性验证器、评审适配接口 |
| 调度入口 | 显式执行或发现持久 READY 记录 | TaskRuntime.execute / wait / serve；无额外通知传输 |

全部资源由宿主显式创建并注入，注册表为空或缺必需能力时直接报错。
SQLite 与文件存储是可选择的适配器，不是引擎在配置错误时自动选择的兜底。
适配器使用统一一致性测试，后续新增数据库实现也必须通过。
禁止把 SQLite 阻塞调用直接放入事件循环，连接与事务使用方式在适配层明确管理。

## 现有模块改造与删除清单

| 现有模块 | 处理 |
| --- | --- |
| core/dispatcher.py 的 AgentEnvelope 与请求等待机制 | 删除旧公开协议，改用任务命令、结果、事件与执行适配 |
| collaboration 的 agent_call | 删除旧字符串参数，接入新的任务工具 |
| swarm 的独立归并与超时结果重建 | 改为批量子任务创建和持久结果聚合 |
| supervisor 的正则、子串匹配、轮询兜底 | 删除，改用严格指派命令 |
| sidecar/orchestration 独立仓储与完成判断 | 并入统一任务内核 |
| POR 的步骤结果与完成判断 | 对接任务契约、子任务状态与验收；不再以 observer 文字独立决定成功 |
| MultiAgentSession 和 SharedContext | 保留讨论用途，工程任务走统一内核 |
| simulation 适配器 | 核对并迁移相关执行入口，保留环境状态与模拟结果语义 |
| compress | 保留可选上下文管理，必要契约输入由内核保护 |
| output_format | 展示格式职责与强制任务协议分离，不能旁路协议校验 |
| Executor、RunControl、checkpoint、写入结算 | 复用并接入持久任务身份和恢复流程 |
| 导出、配置、示例、文档、测试 | 同批迁移，不保留旧 API 自动转换 |

最终不发布兼容层、废弃别名、旧格式解析或双套状态机。
实施中可以分批构建新组件，但最终合入范围必须清除替代后的死代码和旧示例。
重构触及的 fallback 行为逐项核对失败策略，不借此无限扩大到无关功能重写。

## 实施顺序与阶段验收

| 阶段 | 实施内容 | 必须达到的出口 |
| --- | --- | --- |
| P1 协议与基线 | 复核工作区、固化 F01 到 F09、模型与状态定义、接口及边界测试 | 非法状态、非法版本和引用明确拒绝；原问题可重现 |
| P2 持久任务运行时 | 内存与 SQLite 存储、执行适配、领取、去重、事件、取消与恢复 | 单任务闭环可运行；竞争、重启和超时下状态一致 |
| P3 需求与上下文 | 原文版本、约束继承、覆盖、变更传播、ContextManifest | 多层委派及压缩不丢必要输入，旧版本不能误验收 |
| P4 产物与验收 | 不可变产物、工作区隔离、验证器、父任务聚合与集成 | 假成功、产物替换和集成失败均不能 accepted |
| P5 全入口切换 | collaboration、swarm、POR、supervisor、sidecar、simulation 关联路径 | 工程协作入口全部经过统一内核 |
| P6 清理与交付 | 旧协议删除、文档示例、故障注入、质量检查和评测 | 完成端到端验收及残留检查 |

P1 固化接口后才批量迁移调用方。P2 的最小闭环不能跳过结果提交与验收边界，
即使第一版只使用简单确定性验证器，也不把 finished 临时当作 accepted。
每批记录改动、测试结果、已知阻塞与实际差异，不能只记录“已完成编码”。

## 测试与验收矩阵

### 必须自动验证的场景

| 编号 | 场景 | 判定标准 |
| --- | --- | --- |
| T01 | F01 到 F09 的回归 | 新实现达到对应要求，测试验证实际行为 |
| T02 | 重复命令与相同键不同 payload | 相同命令返回同一结果，不同请求明确冲突 |
| T03 | 两个 worker 同时领取 | 只有一个有效所有者，旧 fencing token 无法提交 |
| T04 | 重复提交、竞争状态写入、游标续读 | 状态不回退，事件与状态同事务；无网络通知层 |
| T05 | 提交后、通知前进程退出 | 重启后任务仍可被发现执行 |
| T06 | 工具写入后、结果登记前退出 | 不盲目重试，进入结果核对 |
| T07 | 父任务占满并发配额 | 子任务仍能推进，等待父任务不占执行槽 |
| T08 | 多个任务使用同一 Agent | 会话与运行状态隔离，无跨任务历史污染 |
| T09 | 任务依赖环和资源等待环 | 提前拒绝或明确阻塞，不依靠无限超时逃脱 |
| T10 | 运行中修改需求 | 旧候选不能满足新版本；影响传播可追踪 |
| T11 | 压缩或插件删改必要约束 | 最终模型输入检查失败，不能静默执行 |
| T12 | 必要输入超过预算 | 拆分或报告错误，不截断、不冒充已阅读 |
| T13 | JSON 合法但不满足验收 | 不进入 accepted |
| T14 | 替换文件、错哈希、缺产物 | 验收失败，不能读取新内容沿用旧证据 |
| T15 | 执行者修改验收规则或伪造通过 | 权限或版本检查拒绝 |
| T16 | 子任务通过但集成失败 | 父任务不能 accepted |
| T17 | 取消与接受并发发生 | 事务顺序确定结果，失败一方得到明确冲突 |
| T18 | 超时后外部副作用才返回 | 结算与实际结果一致，不能误报无效果取消 |
| T19 | 跨 scope 的任务、事件、产物读取 | 权限拒绝且无内容泄漏 |
| T20 | 缺资源、损坏存储、验证依赖缺失 | 显式错误，无自动内存或简化校验兜底 |
| T21 | Schema 深层非法字段及类型 | 完整递归校验拒绝 |
| T22 | 引用产物与容量 | 不设 TTL/自动 GC；容量耗尽拒绝写入且已有引用有效 |
| T23 | 中文文本和二进制完整产物 | 字节大小、哈希和来源一致；本期无分页 |
| T24 | 旧 checkpoint 恢复请求 | 明确拒绝任务直接续跑；未知效果由宿主核对，新尝试使用新身份 |

异步测试使用就绪事件和可控时钟或调度，不靠固定 sleep 掩盖竞态。
故障测试必须覆盖真实适配器事务路径，不能全部用永远成功的 mock 替代。
本机多进程用独立进程验证 SQLite 领取竞争与异常退出恢复。

### 真实模型评测

构建有人工明确预期的任务集，覆盖多层委派、需求变更、负面约束、跨任务接口和集成交付。
固定并记录模型版本、配置、输入、预算、工具与验收规则，重复运行并报告波动。

评测指标包括需求遗漏、无证据接受、错误版本接受、集成通过率、恢复成功率、成本和耗时。
协议不变量的自动化测试必须全部通过；真实模型质量与成本如实报告，不能用模型自评分替代结果。
模型评测的数量与预算在建立基线时确定，不预先承诺未经测量的提升百分比。

### 项目质量检查

实现阶段遵循项目现有检查，并在执行时核对实际配置：

```bash
.venv/bin/python -m pytest tests/ -v --tb=short
.venv/bin/python -m compileall -q axc_agent_engine
.venv/bin/python -m ruff check axc_agent_engine tests examples
.venv/bin/python -m ruff format --check axc_agent_engine tests examples
.venv/bin/python -m mypy axc_agent_engine
.venv/bin/python -m build
.venv/bin/python -m twine check dist/*
```

覆盖率运行使用现有 Makefile 的 test-cov 与 test-core-cov 目标，并把新增 tasks 核心纳入正确覆盖范围。
不得通过修改覆盖范围、增加无意义参数化用例或降低阈值掩盖关键路径缺失。
当前配置的整体覆盖门槛为 95%，核心检查目标为 98%；以实施时经确认的项目配置为准。
文档单独修改只做适用的文档检查，不宣称执行过上述代码验证。

## 文档与示例交付

更新 README、README.zh-CN、架构文档、插件开发文档、公共 API 文档、发布记录与导出说明。
涉及 HTTP 参数、事件或错误格式的变化，同步更新对应实际 API 测试。
原设计要求覆盖以下场景；已落地的可运行示例见 [examples/README.md](examples/README.md)，
取消、换版、故障恢复及 worktree 集成还由 `tests/tasks/` 的回归覆盖，不表示每项都有独立示例程序：

- 宿主显式注入存储与验证器的单任务执行。
- 多 Agent 子任务委派、结构化产物交接和父任务验收。
- 并行代码任务的隔离工作区、合并和集成测试。
- 取消、进程重启及未知写入核对。
- 需求变更后旧结果失效及重新验证。

示例不能依靠隐藏默认资源、睡眠等待 consumer 就绪或文本特殊标记才能运行。
正式实现后本文转为设计记录，实际公共使用方式以同步更新的 API 与架构文档为准。

## 工作量与实施风险

前期估算完整升级为 20～35 个工程人日，包含引擎内核、宿主接口、参考实现与测试。
这是评审时的工作量估计，不是自动执行耗时承诺；P1 基线和接口固化后重新评估。
生产跨机器设施接入与部署不包含在上述本期范围内。

| 风险 | 应对 |
| --- | --- |
| 现有未提交改动继续变化 | 开工复核并记录基线，逐文件整合，不覆盖其他工作 |
| 把本地取消误当外部回滚 | 明确副作用声明、结果核对与资源级 fencing |
| 多层抽象重复现有执行器 | 复用 executor、checkpoint 和写入结算，只统一任务职责 |
| 为所有业务设计万能语义语言 | 内核定义通用契约，领域检查由宿主注册 |
| 需求映射形式完整但语义错误 | 原文追踪、独立评审与真实行为验收结合 |
| 拆分后各自正确而整体错误 | 独立集成任务与父任务验收 |
| 两套存储假装强事务 | 明确提交顺序、孤儿产物回收和 checkpoint 恢复核对 |
| 持久层只写接口未验证 | 本期交付真实参考适配器及竞争、重启测试 |

## 完成定义

以下条件同时满足，才能宣布本次重建完成：

- 所有工程协作入口使用统一契约、状态机、产物与验收机制。
- F01 到 F09 已转为回归测试并在新实现中通过。
- 核心不变量有对应的行为测试，故障矩阵完成。
- 多层委派可以追溯原始需求、实际上下文和结果证据。
- 需求更新、取消、超时、重复投递和恢复不会悄悄改变已确认事实。
- 独立验收及父任务集成验收运行于真实产物。
- 显式宿主资源注入与项目模块边界检查通过。
- 旧协议、兼容分支、重复状态机和失效示例已删除。
- 项目适用质量检查通过，未通过项不得被隐藏。
- 文档、示例、公共接口和发布说明与最终行为一致。

## 实施进度与决策记录

### 初次交付进度（2026-11-27 历史记录）

- [x] 完成现有链路评估并记录 9 个针对性复现场景。
- [x] 明确不保留兼容层的方向。
- [x] 建立本设计文档并对照项目规范整理实施约束。
- [x] 用户评审设计并授权实现（2026-11-27，用户指令“开始开发”）。
- [x] P1 协议与基线。
- [x] P2 持久任务运行时。
- [x] P3 需求与上下文。
- [x] P4 产物与验收。
- [x] P5 全入口切换。
- [x] P6 清理、文档、确定性验收与质量检查；真实模型基准未执行，见检查记录。

### 决策记录

| 日期 | 决策 | 状态 |
| --- | --- | --- |
| 2026-11-27 | 不做旧接口兼容，允许重构与删除旧实现 | 用户已明确 |
| 2026-11-27 | 根目录保存详细设计，并遵循项目规范 | 用户已要求 |
| 2026-11-27 | 按本设计开始开发，先建立协议与基线 | 用户已授权 |
| 2026-11-27 | 统一任务内核、版本化需求、独立验收和显式资源注入 | 已实现 |
| 2026-11-27 | 本期交付本地持久参考实现，跨机器生产部署另行接入 | 本地参考实现已验证 |

实施过程中新增决定须记录原因、影响范围和验收变化；已否定的方案不得继续描述为当前实现。
阶段完成时填写实际检查命令与结果，不以计划中的命令代替执行记录。


### 初次实际交付模块（2026-11-27 历史记录）

| 路径 | 实际职责与关键行为 |
| --- | --- |
| `tasks/contracts.py`、`schema.py`、`state.py` | 严格版本化数据、完整本地 JSON Schema、合法状态迁移；拒绝未知字段和外部 Schema 引用 |
| `tasks/service.py`、`ownership.py`、`lifecycle.py` | 原子提交、CAS 领取、续租、幂等、候选提交、取消、未知效果核对和 fencing |
| `tasks/requirements.py`、`context.py` | 原始需求不可变版本、继承与预算检查、需求变更传播、确定性输入及 ContextManifest |
| `tasks/runtime.py`、`execution.py` | 宿主资源注入、Agent 流适配、持久任务发现、独立运行身份、执行期限与等待期限分离 |
| `tasks/binding.py`、`effects.py`、`policy.py` | 模型无法覆盖的当前尝试身份、写入前意图登记、权限交集和工作区路径限制 |
| `tasks/verification.py` | 验收绑定确切契约/候选哈希，当前尝试的必需子任务及依赖全部 accepted 后才能接受父结果 |
| `storage/memory_tasks.py`、`sqlite_tasks.py`、`task_records.py` | 两种存储共用一致性测试，SQLite WAL + BEGIN IMMEDIATE，状态与事件同事务 |
| `storage/task_artifacts.py` | 内存及文件不可变产物，内容与来源哈希校验，容量耗尽不淘汰有效对象 |
| `storage/git_workspaces.py` | 每次尝试独立 worktree，固定 commit，范围检查，二进制 patch 与确定顺序集成 |
| `runtime/execution_slots.py` | 父任务等待后代时释放可挂起执行配额，保留会话互斥，避免容量为 1 时相互等待 |
| `planning/task_por.py` | 任务模式 por_first 提交严格子契约；父结果仍须独立验收 |
| `plugins/builtin/collaboration`、`swarm` | 轻量工具入口，无数据库或资源自建逻辑；只在有效任务上下文中委派 |
| `sidecar/orchestration`、`multi_agent` | 使用同一任务内核，集成独立验收；supervisor 严格命令，无名称子串猜测 |

删除 `core/dispatcher.py`、Engine 的 consumer 生命周期、旧 agent_call/swarm 字符串调用协议、
旧 sidecar 编排仓储及它的独立完成判断。`agent_call` 仍是有效的能力名称，不是旧工具别名。
普通单 Agent 对话、MessageBus 的其他用途和对话内局部 POR 保留各自职责，不取得任务验收权。

### 设计取舍（按当前实现修订）

1. **持久记录即队列。** 没有外部通知传输时再做 outbox 会形成重复设施。现在提交事务写任务和事件，
   宿主 `serve()` 轮询就绪状态；调用方先退出、worker 后启动不会丢任务。未来网络适配须自行保证游标与确认。
2. **恢复采用保守核对。** TaskStore 和已有 CheckpointStore 没有跨资源事务，不自动拼接旧执行现场。
   到期尝试先 BLOCKED，宿主确认效果后才可新建 attempt；模型不能调用 resolve。
3. **必需上下文不可有损压缩。** 原始需求、契约、输入字节、依赖状态与验收证据、必要工具回执完整保留，
   重复值可做无损编码。超 UTF-8 字节或估算输入预算直接失败；不宣称模型已理解或具备自动分片。
4. **先记录写意图，再执行工具。** 已知写入后的验收拒绝同样需要核对；避免重新执行造成重复外部效果。
   仓库内工具声明属于宿主可信边界，内核不能推断错误声明的自定义工具是否真的只读。
5. **工作区与进程隔离职责分开。** Git worktree 负责文件版本与产物，不能限制任意 shell 的宿主访问。
   命令执行必须注入契约对应的 CommandExecutor；不提供时明确拒绝，不能偷偷退回共享本机执行器。
6. **没有假业务验收器。** 内核完整验证协议与验收来源，业务含义仍由宿主注册的检查决定。
   子任务规划器可以提出 checks，最终根契约与独立集成验收不由它改写；字段覆盖不代表语义正确。
7. **保留可审计材料。** 本期不做自动产物 GC 或工作区回收；由宿主在确认没有执行与未知效果后清理。
   文件存储容量/配额、生产身份认证和跨机器基础设施仍是宿主职责。

### F01—F09 回归映射

下列均为真实代码路径上的自动化测试，完整文件在仓库中；不是评估时的临时脚本。

| 原问题 | 已落地验证 |
| --- | --- |
| F01 未订阅丢任务 | `tests/tasks/test_scheduler.py::test_submit_before_worker_start_and_competing_workers_execute_once` |
| F02 cancelled 变空成功 | `tests/tasks/test_runtime.py::test_cancelled_agent_is_not_an_empty_success` |
| F03 等待超时与执行停止混淆 | `tests/tasks/test_scheduler.py::test_wait_timeout_returns_truth_without_cancelling_execution` |
| F04 重复请求重复执行 | `tests/tasks/test_store_service.py::test_duplicate_submit_and_changed_payload`、`test_claim_competition_has_one_owner` |
| F05 结构化结果/产物丢失 | `tests/tasks/test_runtime.py::test_structured_terminal_artifacts_are_preserved_and_bound_into_dependency_context` |
| F06 worker 错误变编排完成 | `tests/sidecar/test_orchestration_service.py::test_failed_worker_prevents_integration_and_is_not_completed` |
| F07 supervisor 名称子串误指派 | `tests/sidecar/test_multi_agent_modes.py` 的严格命令与非法文本用例 |
| F08 A→B→A / 单槽相互等待 | `tests/engine/test_engine_task_lifecycle.py::test_real_engine_nested_tools_work_with_one_execution_slot` |
| F09 批次超时覆盖成功结果 | `tests/tasks/test_batch.py::test_batch_wait_timeout_preserves_completed_result` |

额外覆盖：进程竞争 SQLite 领取；进程在登记写入意图并产生外部效果后异常退出；过期租约 fencing；
旧需求禁止提交；上下文/验收证据伪造；任务树预算、依赖与产物访问限制；内存容量；真实 worktree 二进制补丁、
路径及符号链接逃逸、冲突和独立集成。两种任务存储共享领域行为测试。
续租与验收完成竞争也有回归，终态不能被迟到心跳改写为失败。

### 宿主接入变更

这次是直接替换，不需要也不提供双协议过渡：

- 创建 `TaskResources(scope_id, store, artifacts, verifiers, ...)` 并传给 Engine；代码任务另外注入工作区提供者。
- 宿主先保存原始 RequirementRevision，再提交根 TaskContract；普通 chat 不再自动拥有委派权限。
- 旧字符串调用改为 `delegate_task` / `delegate_tasks`，查询、等待、取消分别使用明确任务工具。
- 消费结构化 TaskRecord / TaskResult；只有 `accepted` 表示所注册验收通过，不能把 done 或自然语言结论当成功。
- 对接真实业务验证器、效果核对与命令隔离器；不存在这些资源时配置或执行明确失败。
- MultiAgentSession 改为 SessionConfig + runtime + contract_factory；OrchestrationService 改为 runtime + OrchestrationPlan。

现有 HTTP 单 Agent 会话接口没有被冒充为通用远程任务 API；需要把任务能力提供给外部客户端时，
宿主按这些新接口建立认证和业务 API。此次没有发布远程标准 A2A 服务。

### 检查记录

质量检查使用本机 Python 3.13.15。项目声明支持 Python 3.11+，本次未声称完成多个 Python 版本的 CI 矩阵。

| 检查 | 实际结果 |
| --- | --- |
| `make test-core-cov` | 1124 passed、2 skipped；核心覆盖率 98.05%，达到原有 98% 门槛，新增 tasks 在范围内 |
| `.venv/bin/pytest tests --cov=axc_agent_engine --cov-report=term-missing:skip-covered --cov-report=html -q` | 2143 passed、2 skipped、1 依赖弃用警告；整体覆盖率 97.38%，达到原有 95% 门槛 |
| `ruff check axc_agent_engine tests examples` | 通过 |
| `ruff format --check axc_agent_engine tests examples` | 450 个文件格式检查通过 |
| `mypy axc_agent_engine` | 280 个源文件通过 |
| `compileall -q axc_agent_engine examples` | 通过 |
| `python -m build` | 隔离构建 wheel 与 sdist 通过；3.4.0 沿用工作区已有版本 |
| `twine check dist/axc_agent_engine-3.4.0*` | 两个包通过 |
| wheel 内容与独立目录导入 | 新 TaskRuntime/SQLite 模块存在，旧 dispatcher 不存在；从仓库外加载 wheel 成功 |
| `python -m examples.10_task_runtime.run` | SQLite 离线示例输出 accepted，独立检查确认 sum=5 |
| `git diff --check` | 通过 |
| 新模块函数长度与参数数量检查 | 新任务模块、参考工作区、执行槽、sidecar 会话及任务测试检查无超限 |

构建初次使用 --no-isolation 时缺少 hatchling，随后使用项目标准隔离构建成功；没有修改全局 Python。
MCP 测试需要监听本机端口，受限沙箱会阻止；完整检查在已获自动批准的本机测试进程中执行。
现有依赖产生一项 Starlette/httpx 弃用警告，不影响测试结果，也未借此扩大依赖迁移范围。

本次没有调用付费真实模型进行质量/成本基准，也没有运行跨机器部署测试。
确定性测试验证协议与执行事实，不能据此宣称任意项目的需求理解已经零误差，或虚构质量提升百分比。


## 全面复审与修复记录 · 2026-11-28

用户要求重新全面审查并直接修复。此次重新阅读项目规则、安全模型，检查任务内核、Agent/工具接入、
持久化、执行配额、checkpoint、工作区、协作插件、POR、sidecar 和文档。保留工作区原有的插件声明等其他改动。
未发现旧 dispatcher、旧字符串委派入口仍可执行；名称残留的测试与无效的关闭参数也已清理。

### 已确认并修复的问题

| 编号 | 复审发现 | 修复与验证 |
| --- | --- | --- |
| R01 | 写入登记只查自身，祖先失效或过期后仍可能登记新效果 | 统一 executing_task/check_ancestors；领取、模型、写入、续租、结果和验收边界检查完整祖先链 |
| R02 | 已知写入但验收拒绝的 BLOCKED 可被取消/需求更新直接变成终态 | 新增独立 reconciliation_required；更改 reason 不再丢失核对事实；先核对再取消 |
| R03 | 父任务失败、恢复和拒绝后，后代仍可能继续；父任务可先于未结算子任务重试 | 失败/恢复/拒绝事务传播取消；父任务核对前检查后代已结束，未知子效果不能绕过 |
| R04 | 取消等待仍重新抢占执行配额，被无关运行拖住 | 只有正常返回的等待才重获配额；取消、异常展开直接退出 |
| R05 | 新 worker 继承父 TaskBinding，验收时恢复到父权限 | 新 worker 建立独立执行作用域并清空继承绑定；只在执行器范围绑定当前尝试 |
| R06 | KeyError 等未列举异常离开执行器后任务仍是 RUNNING | finally 检查已结束操作的真实异常，记录未知效果，原异常继续传播，不增加吞错分支 |
| R07 | serve 扫描期间 close，可能在关闭后再启动工作 | 扫描返回后复核关闭状态，_start 拒绝关闭后的执行 |
| R08 | 领取事务已提交、返回前被取消，留下无人执行的 RUNNING | 对领取操作使用 shield 并在取消时收拢事务；未执行的已领取尝试按 known 取消结算 |
| R09 | 恢复成 BLOCKED 后旧 worker 的心跳永久等待，不能停止旧执行 | 心跳先验证所有权；过期所有者被拒绝并停止操作，不能把 BLOCKED 当作继续运行许可 |
| R10 | 普通 Agent 恢复/分叉任务 checkpoint，绕过任务状态与权限 | checkpoint 写入可信 task_attempt，普通 resume/fork 明确拒绝；真实 Engine 用例覆盖 |
| R11 | 未验证的 VerificationRecord 副本可把字符串作为 passed 写入 | 存储边界再次严格验证验收记录；上下文、工作区及租约也验证输入类型，拒绝损坏快照 |
| R12 | 结果只校验 scope，可携带同 scope 无关任务的产物 | 限定本次生产、显式输入、已验收依赖及当前尝试的已验收子结果；测试同时覆盖拒绝和合法转交 |
| R13 | 参数错误尚未执行工具就记为未结算写入；协议错误被文本化并可能重试 | 写意图移到参数校验后的调用前边界；TaskError 原样传播，不走字符串重试策略 |
| R14 | 多 worker 同时激活依赖完成的任务，正常 CAS 竞争被当成致命异常 | 仅对已证实的版本竞争读取真实状态，其他错误照常抛出 |
| R15 | 需求更新没有传播到间接消费旧结果的任务 | 计算需求、依赖和父子关系的影响闭包；已接受历史保留，活跃消费者取消，待执行消费者失效 |
| R16 | 对过期结果的间接引用仍能通过仅检查当前需求的校验 | 检查传递依赖的需求版本，新提交和执行都不能经中间结果复用过期依据 |
| R17 | 产物全部读入后才发现必需输入超预算 | 根据引用字节数预检 Base64 最小开销；必然超限时在读取前拒绝，完整 prompt 仍进行最终检查 |

这些问题均有对应行为测试。最初一批复现为 16 项失败，修复后通过；后续新增场景也先核实实际行为。
复审新增测试集中在 `tests/tasks/test_review_authority.py`、`test_review_runtime.py` 和 `test_review_tools.py`。
原有内存与 SQLite 共用测试继续执行，未降低覆盖率门槛或排除新代码。

### 旧逻辑与规范清理

- 引擎任务集成测试更名为 `tests/engine/test_engine_task_lifecycle.py`，同步所有引用；删除未使用的 _stream_done。
- 删除已经不产生任何效果的 `Engine.close(timeout=...)` 参数；关闭接口为 `close()`。
- 工具编排拆为有明确状态的 `_ToolInvocation`，移除无调用者的旧包装函数和 11 参数失败函数。
  相关方法均不超过 50 行、5 个参数，保留 pre/post hook、审计、写入结算与取消语义。
- 协作插件初始化调用基类以遵守插件上下文契约；仍不创建宿主资源。
- 更新任务接入、安全模型、架构、发布记录和本设计，纠正“关闭时并行超时”和“任务可独立恢复”的旧描述。
- `tests/core/test_dispatcher_architecture.py` 和部分历史记录里的 dispatcher 名称用于验证其已删除，属于有意保留的回归断言。
- `agent_call` 是仍然有效的能力标识；MessageBus 是其他插件可用的资源，二者都不构成旧 A2A 接口兼容层。

### 复审检查结果

| 检查 | 实际结果 |
| --- | --- |
| 任务专项测试 | 228 passed |
| `make test-core-cov` | 1164 passed、2 skipped；98.09%，通过 98% 门槛 |
| 完整 pytest + coverage | 2180 passed、2 skipped；97.39%，通过 95% 门槛；1 条上游 Starlette/httpx 弃用提示 |
| Ruff 检查、格式检查 | 通过，453 个 Python 文件格式一致 |
| mypy | 280 个源文件通过 |
| compileall | 引擎及 examples 通过 |
| 新增及重写函数规模检查 | 任务内核、复审测试、执行槽、POR 与工具编排无超限 |
| 隔离构建 | wheel 和 sdist 成功生成 |
| `twine check --strict` | 候选版本两个分发包校验通过 |
| 离线 SQLite 示例 | accepted，sum=5 |
| `git diff --check` | 通过 |

未调用真实模型或发布软件包；本次是源代码和本地参考实现的复审验证。
Python 多版本发布矩阵、真实模型业务质量基准、生产基础设施及宿主业务验收依然按原边界单独执行。

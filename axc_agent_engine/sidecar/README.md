# Sidecar 边界说明 / Sidecar Boundary

`sidecar` 是宿主侧主动调用的旁路能力集合，不属于 Agent 核心执行链路。
`sidecar` is a host-invoked set of auxiliary capabilities, not part of the Agent core execution path.

## 边界 / Boundary

- 不从 Agent YAML 自动加载。
  It is not loaded automatically from Agent YAML.
- 不参与默认 ReAct/POR 执行循环。
  It does not participate in the default ReAct/POR execution loop.
- 不改变核心 `Agent`、`Executor`、`PluginManager` 的运行语义。
  It must not change the runtime semantics of `Agent`, `Executor`, or `PluginManager`.
- 只能由宿主应用显式 import 和调用。
  Host applications must import and call these capabilities explicitly.
- 可以复用核心模型、存储协议、TaskRuntime、LLM client，但不能反向污染核心层。
  It may reuse core models, storage protocols, TaskRuntime, and LLM clients, but must not push sidecar concerns back into the core layer.

## 目录职责 / Directory Responsibilities

- `agent_selector/`：宿主侧 Agent 选择，根据任务、能力、标签、成本、延迟和风险做确定性排序。
  Host-side Agent selection that ranks candidates by task, capability, tag, cost, latency, and risk.
- `cost_optimizer/`：成本样本聚合、花费估算和优化建议。
  Cost sample aggregation, spend estimation, and optimization findings.
- `distiller/`：从执行轨迹中蒸馏规则、工具偏好、反模式和 skill 候选。
  Distills rules, tool preferences, anti-patterns, and skill candidates from execution traces.
- `failure_miner/`：聚类失败记录，识别失败类别并给出处理建议。
  Clusters failure records, identifies categories, and suggests follow-up actions.
- `orchestration/`：通过 `OrchestrationService(TaskRuntime)` 提交和执行 `OrchestrationPlan`，要求独立集成契约覆盖全部成员与需求。
  Submits and executes an `OrchestrationPlan` through `TaskRuntime`, with a separate integration contract covering every member and requirement. Task state and cancellation belong to the shared runtime.
- `eval/`：评测执行、LLM-as-judge、人工标注匹配和报告生成。
  Evaluation execution, LLM-as-judge, annotation matching, and report generation.
- `multi_agent/`：多 Agent 会话、调度器、停止条件、persona 和共享上下文。
  Multi-agent sessions, schedulers, stop conditions, persona, and shared context.
- `simulation/`：结构化仿真内核、场景、动作解析、环境、评估器和报告。
  Structured simulation kernel, scenarios, action parsing, environments, evaluators, and reports.

## 设计原则 / Design Principles

- 一种旁路能力一个目录。
  One sidecar capability owns one directory.
- 根包只作命名空间，不聚合导出；每个应用包的 `__init__.py` 是唯一公开导入入口。
  The root is a pure namespace. Import public APIs from each application package, never private modules.
- 旁路能力优先保持纯数据输入输出，避免依赖运行中 Agent 内部状态。
  Sidecar capabilities should prefer explicit data input/output and avoid depending on live Agent internals.
- 代码是负债，功能才是价值；新增旁路前必须确认它不能放在已有目录内。
  Code is liability and behavior is value; add a new sidecar only when it cannot fit an existing directory.
- 注释和 docstring 必须中英双语，便于中文维护和英文生态工具同时理解。
  Comments and docstrings must be bilingual so Chinese maintainers and English ecosystem tooling can both read them.

Semantic stop conditions for debate, backcast and retrospective require an injected utility model unless the host supplies an explicit stop condition. Model and protocol failures propagate; no fallback persona, post or speaker is invented.

可选宿主接口仅以 `None` 表示未提供。已注入的 embedding provider、评测 judge、报告模型/生成器、调度器和停止条件，即使实现了 `__len__` 且当前内容为空，也会按原实例调用；不会因为真值为假改选默认实现。对象生命周期仍归宿主。
Optional host interfaces use only `None` to mean absent. Injected embedding providers, evaluation judges, report models/generators, schedulers and stop conditions remain selected even when they implement `__len__` and currently contain no entries. Their lifecycle remains host-owned.

## Host guides / 宿主指南

- [agent_selector](agent_selector/README.md)
- [cost_optimizer](cost_optimizer/README.md)
- [distiller](distiller/README.md)
- [failure_miner](failure_miner/README.md)
- [orchestration](orchestration/README.md)
- [eval](eval/README.md)
- [simulation](simulation/README.md)
- [multi_agent](multi_agent/README.md)

| Application / 应用 | Public import / 唯一公开导入 | Contract / 契约 |
| --- | --- | --- |
| agent_selector | `axc_agent_engine.sidecar.agent_selector` | [Exports, returns, errors and effects / 导出、返回、异常、副作用](agent_selector/README.md) |
| cost_optimizer | `axc_agent_engine.sidecar.cost_optimizer` | [Exports, returns, errors and effects / 导出、返回、异常、副作用](cost_optimizer/README.md) |
| distiller | `axc_agent_engine.sidecar.distiller` | [Exports, returns, errors and effects / 导出、返回、异常、副作用](distiller/README.md) |
| failure_miner | `axc_agent_engine.sidecar.failure_miner` | [Exports, returns, errors and effects / 导出、返回、异常、副作用](failure_miner/README.md) |
| orchestration | `axc_agent_engine.sidecar.orchestration` | [Exports, returns, errors and effects / 导出、返回、异常、副作用](orchestration/README.md) |
| eval | `axc_agent_engine.sidecar.eval` | [Exports, returns, errors and effects / 导出、返回、异常、副作用](eval/README.md) |
| multi_agent | `axc_agent_engine.sidecar.multi_agent` | [Exports, returns, errors and effects / 导出、返回、异常、副作用](multi_agent/README.md) |
| simulation | `axc_agent_engine.sidecar.simulation` | [Exports, returns, errors and effects / 导出、返回、异常、副作用](simulation/README.md) |

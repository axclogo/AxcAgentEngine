# Structured simulation / 结构化仿真

Host import / 宿主唯一导入路径：`axc_agent_engine.sidecar.simulation`。

公开导出 / Exports: `SIMULATION_MODE_ADAPTERS`, `ActionParseError`, `ActionParser`, `ActionType`, `ActorSelector`, `AgentAction`, `AgentPolicy`, `AgentPolicyAdapter`, `AgentProfile`, `AllActorsSelector`, `DefaultEnvironment`, `DefaultEvaluator`, `DefaultObservationBuilder`, `Environment`, `Evaluator`, `GeneratedSimulationReport`, `LLMSimulationReportGenerator`, `MaxStepsStopCondition`, `Observation`, `ObservationBuilder`, `RoundRobinActorSelector`, `Scenario`, `Scorecard`, `ScriptedPolicy`, `SimulationEvent`, `SimulationEventType`, `SimulationModeAdapter`, `SimulationReport`, `SimulationReportGenerator`, `SimulationRunContext`, `SimulationRunner`, `SimulationScheduling`, `SimulationStep`, `SimulationWorld`, `StateDelta`, `StopCondition`, `WorldState`, `apply_generated_report`, `get_simulation_mode_adapter`.

models.py owns world/actions/events; interfaces.py defines six host ports; defaults.py supplies deterministic implementations; adapters.py bridges public Agents; runner.py executes steps; report.py generates narratives; modes.py supplies scenarios. / 数据、协议、默认实现、Agent适配、运行、报告与场景各自独立。

`SimulationRunner.run(scenario, ...)` returns `SimulationReport`; `stream(...)` yields `SimulationEvent`. Inject `AgentPolicy`, `Environment`, `ObservationBuilder`, `Evaluator`, `ActorSelector` and `StopCondition` through `SimulationWorld`/`SimulationScheduling`. `ScriptedPolicy`, `DefaultEnvironment` and related defaults operate on structured in-memory state. `WorldState.clone()` copies state; `apply_delta(delta)` mutates and returns the same world. A custom environment may perform external effects and owns their contract.

Missing actor policies raise `ValueError`. Supported step failures are visible as ERROR events and a report with `error`, retaining preceding state and timeline; this is not a successful simulation. Unhandled provider/callback exceptions propagate. Cancellation does not promise rollback. `AgentPolicyAdapter.act` calls the public Agent API; `ActionParser.parse` returns an action or raises `ActionParseError` for invalid syntax. `get_simulation_mode_adapter` raises `ValueError` for an unknown mode; adapters build scenarios/runners without executing them.

`LLMSimulationReportGenerator(model)` requires an explicit model (`None` raises `ValueError`). `generate(report)` returns `GeneratedSimulationReport`; provider failures propagate, malformed JSON raises `JSONDecodeError`, and invalid summary/list shapes raise `TypeError`. It does not silently return the previous summary. `apply_generated_report` mutates the given report's narrative and metrics. Report-generation failure prevents a fabricated DONE report, while already-applied environment effects remain.

仿真结果不是现实业务验收。提示词构造不属于公开接口；模型和环境资源仍归宿主，运行器不会关闭它们。

[Sidecar boundary / 边界](../README.md) · [SDK](../../../docs/SDK.md)

Model injection uses `LLMProvider` from `axc_agent_engine.host`, especially its async `ask(prompt, **options) -> str`; no model credentials or clients are created internally. / 模型注入复用主门面的 `LLMProvider`，不在应用内部创建凭据或客户端。

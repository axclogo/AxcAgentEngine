# Multi-Agent host applications / 多 Agent 宿主应用

Host import / 宿主唯一导入路径：`axc_agent_engine.sidecar.multi_agent`。

公开导出 / Exports: `AllParallelScheduler`, `CausalChainStop`, `ConsensusStop`, `DebateScheduler`, `GoalReachedStop`, `MaxRoundsStop`, `MultiAgentEvent`, `MultiAgentEventType`, `MultiAgentSession`, `RedBlueScheduler`, `RoundRobinScheduler`, `Scheduler`, `SchedulerActorSelector`, `SessionConfig`, `SessionMode`, `SessionTurn`, `SharedContext`, `SimulationAgents`, `SimulationSession`, `StopCondition`, `SupervisorCommand`, `SupervisorScheduler`.

session.py coordinates accepted task turns; shared_context.py holds context; scheduler/ selects speakers; stop_condition/ decides termination; simulation_session.py bridges the simulation application. / 任务轮次、共享上下文、发言调度、终止条件和仿真桥接职责分离。

`MultiAgentSession(agents, host.tasks, contract_factory, config)` requires a `TaskSubmission` factory. `stream()` yields `MultiAgentEvent`; `run()` joins message text. Each turn is a real task and must be independently accepted; task/provider errors propagate. Invalid rounds, absent required agents/model/factory raise `ValueError`. `stop()` requests stopping at the next boundary; it does not cancel or undo an active task's writes.

Inject `Scheduler.select_speakers/steps_per_round` and async `StopCondition.should_stop` through `SessionConfig`; their failures propagate. Built-in round-robin, parallel, debate, red/blue and supervisor schedulers select actors. Semantic consensus/causal/goal stops require an explicit utility model unless replaced with a host stop condition. `SupervisorCommand` is structured output, not a public prompt.

`SharedContext` retains and returns message dictionaries (not isolated deep copies); `get_last_message` may return `None`. `SimulationAgents` and `SimulationSession` bridge Agents/policies to the separate simulation API; `run` returns `SimulationReport` with that application's error semantics. No automatic YAML loading or kernel registration occurs; host-owned Agents, tasks and models are not closed by these applications.

协作回合的接受状态由任务独立验收决定，不能用聊天完成替代。调度器与停止条件即使为空Sized实例仍会被调用。

[Sidecar boundary / 边界](../README.md) · [SDK](../../../docs/SDK.md)

Model injection uses `LLMProvider` from `axc_agent_engine.host`, especially its async `ask(prompt, **options) -> str`; no model credentials or clients are created internally. / 模型注入复用主门面的 `LLMProvider`，不在应用内部创建凭据或客户端。

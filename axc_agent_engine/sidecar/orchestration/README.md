# Task orchestration / 任务编排

Host import / 宿主唯一导入路径：`axc_agent_engine.sidecar.orchestration`。

公开导出 / Exports: `OrchestrationPlan`, `OrchestrationService`.

service.py defines the validated plan and orchestrates the injected task service. / service.py 定义计划约束并调用注入的任务服务。

Construct `OrchestrationService(host.tasks)` and an `OrchestrationPlan`. `submit(plan)` returns task records after atomic batch submission. `execute(plan)` submits, executes the tasks, and returns the integration task record; inspect its status rather than assuming acceptance. The plan requires distinct task IDs and a dedicated integration contract covering every member and requirement. Invalid plans raise `InvalidTaskError`; missing/conflicting task/requirement records and store/provider errors follow the main TaskRuntime contract.

任务服务、资源、取消和独立验收均归 `host.tasks`；编排器不接管资源关闭。提交和执行会持久化任务并可能产生外部副作用，失败不代表回滚已执行的业务写入。参见 [任务契约](../../../docs/TASK_RUNTIME.md)。

[Sidecar boundary / 边界](../README.md) · [SDK](../../../docs/SDK.md)

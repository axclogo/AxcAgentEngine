"""Engineering orchestration uses persisted tasks and an integration contract. 工程编排使用持久任务及集成验收契约。"""

from typing import Self

from pydantic import Field, model_validator

from axc_agent_engine.plugins.runtime.task_runtime.contracts import TaskRuntime
from axc_agent_engine.plugins.runtime.task_runtime.models import Identifier, ProtocolRecord, TaskRecord, TaskSubmission


class OrchestrationPlan(ProtocolRecord):
	tasks: tuple[TaskSubmission, ...] = Field(min_length=1)
	integration_task_id: Identifier

	@model_validator(mode="after")
	def require_integration(self) -> Self:
		by_id = {item.contract.task_id: item.contract for item in self.tasks}
		if len(by_id) != len(self.tasks) or self.integration_task_id not in by_id:
			raise ValueError("Plan requires unique tasks and an explicit integration task")
		integration = by_id[self.integration_task_id]
		if not (by_id.keys() - {self.integration_task_id}) <= set(integration.dependencies):
			raise ValueError("Integration must depend on every plan task")
		required = {ref for task in by_id.values() for ref in task.requirements}
		if not required <= set(integration.requirements):
			raise ValueError("Integration must cover all plan requirements")
		return self


class OrchestrationService:
	def __init__(self, runtime: TaskRuntime) -> None:
		self.runtime = runtime

	async def submit(self, plan: OrchestrationPlan) -> list[TaskRecord]:
		validated = OrchestrationPlan.model_validate_json(plan.model_dump_json())
		return await self.runtime.submit_tasks(validated.tasks)

	async def execute(self, plan: OrchestrationPlan) -> TaskRecord:
		await self.submit(plan)
		await self.runtime.execute_tasks(tuple(item.contract.task_id for item in plan.tasks))
		return await self.runtime.get_task(plan.integration_task_id)

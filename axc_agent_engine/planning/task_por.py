"""Task-mode POR plans are strict delegated contracts. 任务模式 POR 使用严格委派契约规划。"""

import asyncio
from collections.abc import AsyncGenerator

from axc_agent_engine.core.events import Event
from axc_agent_engine.plugins.strategies.react import ReActLoop
from axc_agent_engine.plugins.strategy import ModelReply, StrategyRuntime
from axc_agent_engine.runtime.policy import CapabilityPolicyEvaluator, PolicyRequest
from axc_agent_engine.tasks.delegation import DelegationBatch, TaskAccess
from axc_agent_engine.tasks.errors import TaskError, TaskErrorCode
from axc_agent_engine.tasks.model_context import task_observation
from axc_agent_engine.tasks.policy import task_policy
from axc_agent_engine.tasks.runtime import TaskRuntime
from axc_agent_engine.tasks.schema import canonical_json
from axc_agent_engine.tasks.tool_context import remember_tool_context


class ContractPORLoop:
	def __init__(self, runtime: StrategyRuntime, tasks: TaskRuntime) -> None:
		self.runtime = runtime
		self.tasks = tasks
		self.access = TaskAccess(tasks, frozenset(), frozenset())

	async def run(self, message: str, state: dict | None) -> AsyncGenerator[Event, None]:
		if state is not None:
			raise TaskError(TaskErrorCode.OUTCOME_UNKNOWN, "Reconcile the task attempt before restarting its plan")
		self.runtime.begin_round()
		self.runtime.append_message({"role": "user", "content": self._planning_prompt()})
		content = ""
		async for item in self.runtime.call_model(message):
			if isinstance(item, ModelReply):
				if item.message.get("tool_calls"):
					raise TaskError(TaskErrorCode.INVALID_CONTRACT, "Planning must return contracts, not tool calls")
				content = item.message.get("content", "")
			else:
				yield item
		batch = DelegationBatch.model_validate_json(content)
		self._authorize(batch)
		submissions = tuple([await self.access.proposal(proposal) for proposal in batch.tasks])
		await self.tasks.submit_many(submissions)
		ids = tuple(item.contract.task_id for item in submissions)
		await self.runtime.save_state("task_plan", {"task_ids": list(ids)})
		yield Event.plan_created("task_contracts", [{"task_id": task_id} for task_id in ids])
		records = await asyncio.gather(*(self.tasks.wait(task_id) for task_id in ids))
		observations = [task_observation(record) for record in records]
		remember_tool_context(
			self.runtime.context,
			"por_plan",
			{f"task:{item['contract']['scope_id']}:{item['contract']['task_id']}": item for item in observations},
		)
		self.runtime.append_message({"role": "assistant", "content": content})
		self.runtime.append_message(
			{
				"role": "user",
				"content": (
					"子任务的真实状态和验收证据如下。仅使用已验收交付；失败任务可通过已授权工具纠错或替代。"
					"未知副作用必须先核对，不得重复写入。遵守剩余预算，最终调用 submit_task_result 提交独立验收。\n"
					+ canonical_json(observations)
				),
			}
		)
		async for event in ReActLoop(self.runtime).run(message, None):
			yield event

	def _authorize(self, batch: DelegationBatch) -> None:
		ctx = self.runtime.context
		evaluator = (
			CapabilityPolicyEvaluator(ctx.config.allowed_capabilities)
			if ctx.services.policy_evaluator is None
			else ctx.services.policy_evaluator
		)
		for proposal in batch.tasks:
			request = PolicyRequest(capability="agent_call", tool_name="por.plan", arguments=proposal.model_dump())
			if not task_policy(request).allowed or not evaluator.evaluate(request).allowed:
				raise TaskError(TaskErrorCode.FORBIDDEN, "Host or task policy denied POR delegation")

	def _planning_prompt(self) -> str:
		return (
			"将当前任务分解为可独立验收的子任务，只返回下列 Schema 对应的 JSON。"
			"保留原始需求 ID；子任务自动继承原始版本和约束。选择已注册的执行 Agent 和宿主验收器。"
			"依赖用 task_id 引用，不得依赖父任务；不得用自然语言代替验收契约。\n"
			+ canonical_json(self.tasks.resources.verifiers.parameter_schema(DelegationBatch.model_json_schema()))
		)

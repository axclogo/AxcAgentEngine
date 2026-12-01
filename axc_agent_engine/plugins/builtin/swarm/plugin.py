"""Submit task DAGs atomically and preserve individual results. 原子提交任务依赖图并保留独立结果。"""

from typing import Any

from axc_agent_engine.core.schema import ToolDefinition
from axc_agent_engine.plugins.base import BasePlugin
from axc_agent_engine.plugins.builtin.config_schemas import SWARM_CONFIG_SCHEMA
from axc_agent_engine.plugins.builtin.declarations import CAPABILITY_DECLARATIONS, TOOL_DECLARATIONS, TOOL_DESCRIPTIONS
from axc_agent_engine.plugins.context import PluginContext
from axc_agent_engine.tasks.delegation import DelegationBatch, TaskAccess
from axc_agent_engine.tasks.model_context import task_output
from axc_agent_engine.tasks.schema import canonical_json
from axc_agent_engine.tools.tool_output import ToolOutput


class SwarmPlugin(BasePlugin):
	name = "swarm"
	display_name = "并行调度"
	priority = 40
	version = "4.0.0"
	config_schema = SWARM_CONFIG_SCHEMA
	tool_declarations = TOOL_DECLARATIONS["swarm"]
	capability_declarations = CAPABILITY_DECLARATIONS["swarm"]

	def initialize(self, config: dict, plugin_ctx: PluginContext) -> None:
		if plugin_ctx.task_runtime is None:
			raise ValueError("swarm requires explicitly injected TaskResources")
		super().initialize(config, plugin_ctx)
		self._access = TaskAccess(
			plugin_ctx.task_runtime,
			frozenset(config.get("allowed_agents", [])),
			frozenset(config.get("denied_agents", [])),
		)

	def get_tools(self) -> list[ToolDefinition]:
		return [
			ToolDefinition(
				name="delegate_tasks",
				display_name="分派多智能体任务",
				description=TOOL_DESCRIPTIONS["delegate_tasks"],
				parameters=self._access.runtime.resources.verifiers.parameter_schema(
					DelegationBatch.model_json_schema()
				),
				is_read_only=False,
				timeout=0,
				capability="agent_call",
				risk_level="moderate",
				execute=self._delegate,
				validate_arguments=self._validate_arguments,
			)
		]

	async def _validate_arguments(self, args: dict) -> None:
		batch = DelegationBatch.model_validate_json(canonical_json(args))
		for proposal in batch.tasks:
			submission = await self._access.proposal(proposal)
			await self._access.runtime.validate_resources(submission.contract)

	async def _delegate(self, args: dict[str, Any], context: dict[str, Any]) -> ToolOutput:
		batch = DelegationBatch.model_validate_json(canonical_json(args))
		submissions = tuple([await self._access.proposal(proposal) for proposal in batch.tasks])
		await self._access.runtime.submit_many(submissions)
		records = await self._access.runtime.execute_many(tuple(item.contract.task_id for item in submissions))
		outputs = [task_output(record) for record in records]
		return ToolOutput(
			content={"tasks": [output.content for output in outputs]},
			content_type="json",
			summary="各子任务状态已持久记录",
			context_records={key: value for output in outputs for key, value in output.context_records.items()},
		)

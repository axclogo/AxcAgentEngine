"""Submit task DAGs atomically and preserve individual results. 原子提交任务依赖图并保留独立结果。"""

from dataclasses import replace
from pathlib import Path
from typing import Any

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.kernel import load_manifest
from axc_agent_engine.plugins.general.coordination.swarm.config_schema import SWARM_CONFIG_SCHEMA
from axc_agent_engine.plugins.general.coordination.swarm.declarations import CAPABILITY_DECLARATIONS, TOOL_DECLARATIONS
from axc_agent_engine.plugins.runtime.task_runtime.contracts import TASKS
from axc_agent_engine.plugins.runtime.task_runtime.errors import CorrectableTaskError, InvalidTaskError
from axc_agent_engine.plugins.runtime.task_runtime.proposals import DelegationBatch
from axc_agent_engine.plugins.runtime.task_runtime.schema import canonical_json


class SwarmPlugin(BasePlugin):
	category = "capability"
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	services = (TASKS,)
	priority = 40
	config_schema = SWARM_CONFIG_SCHEMA
	tool_declarations = TOOL_DECLARATIONS
	capability_declarations = CAPABILITY_DECLARATIONS

	def initialize(self, config: dict, plugin_ctx: PluginContext) -> None:
		if plugin_ctx.capabilities is None:
			raise ValueError("swarm requires explicitly injected TaskResources")
		super().initialize(config, plugin_ctx)
		self._set_declaration_context(config)
		self._access = plugin_ctx.capabilities.require(TASKS).delegation_access(
			frozenset(config.get("allowed_agents", [])),
			frozenset(config.get("denied_agents", [])),
		)
		self._declared_tools = tuple(
			replace(item, parameters=self._access.parameter_schema(item.parameters)) for item in self.tool_declarations
		)

	def get_tools(self) -> list[ToolDefinition]:
		return [
			self._tool_definition(
				"delegate_tasks",
				ToolExecution(
					is_read_only=False,
					timeout=0,
					execute=self._delegate,
					validate_arguments=self._validate_arguments,
				),
			)
		]

	async def _validate_arguments(self, args: dict) -> None:
		try:
			batch = DelegationBatch.model_validate_json(canonical_json(args))
		except InvalidTaskError as exc:
			raise CorrectableTaskError(str(exc)) from exc
		await self._access.validate_batch(batch)

	async def _delegate(self, args: dict[str, Any], context: dict[str, Any]) -> ToolOutput:
		batch = DelegationBatch.model_validate_json(canonical_json(args))
		records = await self._access.delegate_batch(batch)
		outputs = [self._access.output(record) for record in records]
		return ToolOutput(
			content={"tasks": [output.content for output in outputs]},
			content_type="json",
			summary="各子任务状态已持久记录",
			context_records={key: value for output in outputs for key, value in output.context_records.items()},
		)

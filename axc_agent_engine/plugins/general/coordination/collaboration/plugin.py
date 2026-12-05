"""Typed task delegation and inspection tools. 类型化任务委派和查询工具。"""

from collections.abc import Awaitable, Callable
from functools import partial
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.kernel import load_manifest
from axc_agent_engine.plugins.general.coordination.collaboration.config_schema import COLLABORATION_CONFIG_SCHEMA
from axc_agent_engine.plugins.general.coordination.collaboration.declarations import (
	CAPABILITY_DECLARATIONS,
	TOOL_DECLARATIONS,
)
from axc_agent_engine.plugins.runtime.task_runtime.contracts import TASKS
from axc_agent_engine.plugins.runtime.task_runtime.errors import CorrectableTaskError, InvalidTaskError
from axc_agent_engine.plugins.runtime.task_runtime.proposals import (
	ArtifactPublication,
	Delegation,
	TaskCancellation,
	TaskSelector,
	TaskWait,
)
from axc_agent_engine.plugins.runtime.task_runtime.schema import canonical_json


class CollaborationPlugin(BasePlugin):
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	services = (TASKS,)
	priority = 40
	config_schema = COLLABORATION_CONFIG_SCHEMA
	tool_declarations = TOOL_DECLARATIONS
	capability_declarations = CAPABILITY_DECLARATIONS

	def initialize(self, config: dict, plugin_ctx: PluginContext) -> None:
		if plugin_ctx.capabilities is None:
			raise ValueError("collaboration requires explicitly injected TaskResources")
		super().initialize(config, plugin_ctx)
		self._access = plugin_ctx.capabilities.require(TASKS).delegation_access(
			frozenset(config.get("allowed_agents", [])),
			frozenset(config.get("denied_agents", [])),
		)
		self._expose_agent_list = config.get("expose_agent_list", True)

	def get_tools(self) -> list[ToolDefinition]:
		tools = [
			self._access.reconciliation_tool(),
			self._tool("delegate_task", Delegation, self._delegate),
			self._tool("inspect_task", TaskSelector, self._inspect),
			self._tool("wait_task", TaskWait, self._wait),
			self._tool("cancel_task", TaskCancellation, self._cancel),
			self._tool("publish_task_artifact", ArtifactPublication, self._publish),
		]
		if self._expose_agent_list:
			tools.append(self._tool("agent_list", None, self._list))
		return tools

	def _tool(
		self, name: str, model: type[BaseModel] | None, execute: Callable[..., Awaitable[ToolOutput]]
	) -> ToolDefinition:
		declaration = next(item for item in self.tool_declarations if item.name == name)
		return ToolDefinition(
			name=name,
			display_name=declaration.display_name,
			description=declaration.description,
			parameters=self._access.parameter_schema(model.model_json_schema())
			if model
			else {"type": "object", "properties": {}, "additionalProperties": False},
			is_read_only=name in {"agent_list", "inspect_task"},
			capability=declaration.capability,
			risk_level=declaration.risk_level,
			timeout=0,
			orchestration_timeout=self._wait_timeout if model is TaskWait else None,
			execute=execute,
			validate_arguments=partial(self._validate_arguments, model) if model else None,
		)

	@staticmethod
	def _wait_timeout(args: dict) -> float:
		try:
			return TaskWait.model_validate_json(canonical_json(args)).timeout_seconds + 1
		except InvalidTaskError as exc:
			raise CorrectableTaskError(str(exc)) from exc

	async def _validate_arguments(self, model: type[BaseModel], args: dict) -> None:
		try:
			request = model.model_validate_json(canonical_json(args))
		except InvalidTaskError as exc:
			raise CorrectableTaskError(str(exc)) from exc
		if isinstance(request, Delegation):
			await self._access.validate_delegation(request)
		elif isinstance(request, TaskSelector):
			await self._access.validate_selector(request)
		elif isinstance(request, ArtifactPublication):
			self._access.validate_publication()

	async def _delegate(self, args: dict[str, Any], context: dict[str, Any]) -> ToolOutput:
		proposal = Delegation.model_validate_json(canonical_json(args))
		record = await self._access.delegate(proposal)
		return self._access.output(record)

	async def _inspect(self, args: dict[str, Any], context: dict[str, Any]) -> ToolOutput:
		selector = TaskSelector.model_validate_json(canonical_json(args))
		record = await self._access.authorize(selector.task_id)
		return self._access.output(record)

	async def _wait(self, args: dict[str, Any], context: dict[str, Any]) -> ToolOutput:
		selector = TaskWait.model_validate_json(canonical_json(args))
		record = await self._access.wait(selector)
		return self._access.output(record)

	async def _cancel(self, args: dict[str, Any], context: dict[str, Any]) -> ToolOutput:
		request = TaskCancellation.model_validate_json(canonical_json(args))
		record = await self._access.cancel(request)
		return self._access.output(record)

	async def _list(self, args: dict[str, Any], context: dict[str, Any]) -> ToolOutput:
		agents = [
			{"name": agent.name, "description": agent.description}
			for agent in self._plugin_ctx.list_agents()
			if self._access.allows(agent.name)
		]
		return ToolOutput.json_output({"agents": agents}, summary=f"{len(agents)} agents available")

	async def _publish(self, args: dict[str, Any], context: dict[str, Any]) -> ToolOutput:
		request = ArtifactPublication.model_validate_json(canonical_json(args))
		ref = await self._access.publish(request)
		data = ref.model_dump(mode="json")
		return ToolOutput(
			content=data,
			content_type="json",
			summary=f"不可变产物：{ref.artifact_id}",
			context_records={f"artifact:{ref.scope_id}:{ref.artifact_id}": data},
		)

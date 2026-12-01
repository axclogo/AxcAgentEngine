"""Typed task delegation and inspection tools. 类型化任务委派和查询工具。"""

from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any

from pydantic import BaseModel

from axc_agent_engine.core.schema import ToolDefinition
from axc_agent_engine.plugins.base import BasePlugin
from axc_agent_engine.plugins.builtin.config_schemas import COLLABORATION_CONFIG_SCHEMA
from axc_agent_engine.plugins.builtin.declarations import CAPABILITY_DECLARATIONS, TOOL_DECLARATIONS
from axc_agent_engine.plugins.context import PluginContext
from axc_agent_engine.tasks.binding import TaskBinding, current_binding
from axc_agent_engine.tasks.delegation import (
	ArtifactPublication,
	Delegation,
	TaskAccess,
	TaskCancellation,
	TaskSelector,
	TaskWait,
)
from axc_agent_engine.tasks.errors import TaskError, TaskErrorCode
from axc_agent_engine.tasks.model_context import task_output
from axc_agent_engine.tasks.schema import canonical_json
from axc_agent_engine.tools.tool_output import ToolOutput


class CollaborationPlugin(BasePlugin):
	name = "collaboration"
	display_name = "Agent 协作"
	priority = 40
	version = "4.0.0"
	config_schema = COLLABORATION_CONFIG_SCHEMA
	tool_declarations = TOOL_DECLARATIONS["collaboration"]
	capability_declarations = CAPABILITY_DECLARATIONS["collaboration"]

	def initialize(self, config: dict, plugin_ctx: PluginContext) -> None:
		if plugin_ctx.task_runtime is None:
			raise ValueError("collaboration requires explicitly injected TaskResources")
		super().initialize(config, plugin_ctx)
		self._access = TaskAccess(
			plugin_ctx.task_runtime,
			frozenset(config.get("allowed_agents", [])),
			frozenset(config.get("denied_agents", [])),
		)
		self._expose_agent_list = config.get("expose_agent_list", True)

	def get_tools(self) -> list[ToolDefinition]:
		from axc_agent_engine.tasks.reconciliation_tool import reconciliation_tool

		tools = [
			reconciliation_tool(),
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
			parameters=self._access.runtime.resources.verifiers.parameter_schema(model.model_json_schema())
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
		return TaskWait.model_validate_json(canonical_json(args)).timeout_seconds + 1

	async def _validate_arguments(self, model: type[BaseModel], args: dict) -> None:
		request = model.model_validate_json(canonical_json(args))
		if isinstance(request, Delegation):
			submission = await self._access.proposal(request)
			await self._access.runtime.validate_submission(submission.contract, submission.idempotency_key)
		elif isinstance(request, TaskSelector):
			record = await self._access.authorize(request.task_id)
			if isinstance(request, TaskCancellation) and record.state_version != request.expected_version:
				raise TaskError(TaskErrorCode.REVISION_CONFLICT, "Task changed concurrently")
		elif isinstance(request, ArtifactPublication):
			self._publication_binding()

	async def _delegate(self, args: dict[str, Any], context: dict[str, Any]) -> ToolOutput:
		proposal = Delegation.model_validate_json(canonical_json(args))
		submission = await self._access.proposal(proposal)
		record = await self._access.runtime.submit(submission.contract, submission.idempotency_key)
		return task_output(record)

	async def _inspect(self, args: dict[str, Any], context: dict[str, Any]) -> ToolOutput:
		selector = TaskSelector.model_validate_json(canonical_json(args))
		record = await self._access.authorize(selector.task_id)
		return task_output(record)

	async def _wait(self, args: dict[str, Any], context: dict[str, Any]) -> ToolOutput:
		selector = TaskWait.model_validate_json(canonical_json(args))
		await self._access.authorize(selector.task_id)
		record = await self._access.runtime.wait(selector.task_id, selector.timeout_seconds)
		return task_output(record)

	async def _cancel(self, args: dict[str, Any], context: dict[str, Any]) -> ToolOutput:
		request = TaskCancellation.model_validate_json(canonical_json(args))
		await self._access.authorize(request.task_id)
		record = await self._access.runtime.cancel(request.task_id, request.expected_version, request.reason)
		return task_output(record)

	async def _list(self, args: dict[str, Any], context: dict[str, Any]) -> ToolOutput:
		agents = [
			{"name": agent.name, "description": agent.description}
			for agent in self._plugin_ctx.list_agents()
			if self._access.allows(agent.name)
		]
		return ToolOutput.json_output({"agents": agents}, summary=f"{len(agents)} agents available")

	async def _publish(self, args: dict[str, Any], context: dict[str, Any]) -> ToolOutput:
		request = ArtifactPublication.model_validate_json(canonical_json(args))
		binding = self._publication_binding()
		ref = await self._access.runtime.publish_artifact(
			binding.lease, request.content.encode("utf-8"), request.media_type
		)
		data = ref.model_dump(mode="json")
		return ToolOutput(
			content=data,
			content_type="json",
			summary=f"不可变产物：{ref.artifact_id}",
			context_records={f"artifact:{ref.scope_id}:{ref.artifact_id}": data},
		)

	def _publication_binding(self) -> TaskBinding:
		binding = current_binding()
		if binding is None or binding.service is not self._access.runtime.service:
			raise TaskError(TaskErrorCode.FORBIDDEN, "Artifact publication requires the current task attempt")
		return binding

"""Approve tools and ask questions through paired interactions. 通过成对交互审批工具和向用户提问。"""

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING

from axc_agent_engine.extensions.base import BasePlugin, PreToolCallDecision
from axc_agent_engine.extensions.interaction import InteractionReply
from axc_agent_engine.extensions.risk import RISK_CLASSIFIER
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_call import TOOL_PREVIEW, FilePreviewError, ToolCallRuntime
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.kernel import load_manifest
from axc_agent_engine.plugins.general.governance.human_in_the_loop.config_schema import HUMAN_IN_THE_LOOP_CONFIG_SCHEMA
from axc_agent_engine.plugins.general.governance.human_in_the_loop.declarations import (
	CAPABILITY_DECLARATIONS,
	TOOL_DECLARATIONS,
	TOOL_DESCRIPTIONS,
)

if TYPE_CHECKING:
	from axc_agent_engine.extensions.context import PluginContext
	from axc_agent_engine.extensions.execution import ExecutionContext


class HumanInTheLoopPlugin(BasePlugin):
	"""Pause high-risk tool calls for external approval. 拦截危险工具调用并等待外部审批。"""

	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	services = (
		RISK_CLASSIFIER,
		TOOL_PREVIEW,
	)
	priority = 8
	config_schema = HUMAN_IN_THE_LOOP_CONFIG_SCHEMA
	tool_declarations = TOOL_DECLARATIONS
	capability_declarations = CAPABILITY_DECLARATIONS

	def initialize(self, config: dict, plugin_ctx: "PluginContext") -> None:
		self._risk_threshold = config.get("risk_threshold", "dangerous")
		self._timeout = config.get("timeout", 300)
		self._auto_approve_tools = set(config.get("auto_approve", []))
		self._enable_ask_human = config.get("ask_human", True)

	def get_tools(self) -> list[ToolDefinition]:
		"""Expose human interaction tools owned by this plugin. 提供此插件管理的人工交互工具。"""
		if not self._enable_ask_human:
			return []
		return [
			ToolDefinition(
				name="ask_human",
				display_name="请求人工确认",
				description=TOOL_DESCRIPTIONS["ask_human"],
				parameters={
					"type": "object",
					"properties": {
						"question": {"type": "string", "description": "要询问的问题"},
						"options": {"type": "array", "items": {"type": "string"}, "description": "可选项"},
					},
					"required": ["question"],
				},
				execute=self._ask_human,
				capability="human_approval",
			)
		]

	async def pre_tool_call(
		self, exec_ctx: "ExecutionContext", tool_name: str, arguments: dict
	) -> tuple[bool, dict] | PreToolCallDecision:
		"""Check risk and await approval when required. 检查风险等级，必要时等待审批。"""
		tool = _invocation(exec_ctx).tool_def
		if tool is None:
			return PreToolCallDecision(False, arguments, self.name, f"Unknown tool: {tool_name}", "tool.unknown")
		from axc_agent_engine.extensions.execution_hooks import current_execution_hooks

		_invocation(exec_ctx).approval_preview = await current_execution_hooks().approval_preview(exec_ctx, arguments)
		if tool_name in self._auto_approve_tools:
			return True, arguments
		risk = exec_ctx.services.require(RISK_CLASSIFIER)(tool_name, arguments, static_risk=tool.risk_level)
		if _risk_level(risk) < _risk_level(self._risk_threshold):
			return True, arguments
		if exec_ctx.runtime.interaction_channel is None:
			return PreToolCallDecision(
				False,
				arguments,
				self.name,
				"当前运行环境没有配置人工交互通道",
				"tool.rejected_by_human_in_the_loop",
			)
		return await self._request_approval(exec_ctx, tool_name, arguments, risk)

	async def _request_approval(
		self, exec_ctx: "ExecutionContext", tool_name: str, arguments: dict, risk: str
	) -> tuple[bool, dict] | PreToolCallDecision:
		channel = exec_ctx.runtime.interaction_channel
		assert channel is not None
		file_changes = await exec_ctx.services.require(TOOL_PREVIEW)(exec_ctx, arguments)
		fields = {
			"tool_name": tool_name,
			"arguments": arguments,
			"risk_level": risk,
			"file_changes": file_changes,
			**_invocation(exec_ctx).approval_preview,
		}
		try:
			response = await channel.request_interaction("approval_request", fields, self._timeout)
			return self._approval_decision(exec_ctx, tool_name, arguments, response)
		except TimeoutError:
			return PreToolCallDecision(
				False, arguments, self.name, f"等待人工审批超时({self._timeout}s)", "tool.rejected_by_human_in_the_loop"
			)

	def _approval_decision(self, ctx: "ExecutionContext", name: str, arguments: dict, response: InteractionReply):
		if response["approved"]:
			from axc_agent_engine.extensions.approval import ToolApproval

			_invocation(ctx).approval = ToolApproval(status="approved", request_id=response["request_id"])
			return True, arguments
		reason = response.get("reason") or "人工审批拒绝"
		return PreToolCallDecision(False, arguments, self.name, reason, "tool.rejected_by_human_in_the_loop")

	async def _ask_human(self, args: dict, context: dict) -> ToolOutput:
		question = args.get("question", "")
		options = args.get("options", [])
		if not question:
			return ToolOutput.error("question cannot be empty")
		channel = context.get("interaction_channel")
		if channel is None:
			return ToolOutput.error("当前运行环境没有配置人工交互通道")
		try:
			response = await channel.request_interaction(
				"question", {"question": question, "options": options}, self._timeout
			)
			return ToolOutput.json_output({"answer": response["answer"]}, summary=f"用户回复：{response['answer']}")
		except TimeoutError:
			return ToolOutput.error(f"Waiting for user reply timeout ({self._timeout}s)")


def _risk_level(risk_name: str) -> int:
	levels = {"safe": 0, "moderate": 1, "dangerous": 2, "blocked": 3}
	if risk_name not in levels:
		raise ValueError(f"Unknown risk level: {risk_name}")
	return levels[risk_name]


def _invocation(ctx: "ExecutionContext") -> ToolCallRuntime:
	metadata = ctx.runtime.plugin_states.get("_tool_runtime_contexts", {}).get(id(asyncio.current_task()))
	if metadata is None:
		raise FilePreviewError("Tool approval requires an active invocation")
	return metadata["runtime"]

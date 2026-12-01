"""Approve tools and ask questions through paired interactions. 通过成对交互审批工具和向用户提问。"""

import asyncio
from typing import TYPE_CHECKING

from axc_agent_engine.core.schema import ToolDefinition
from axc_agent_engine.plugins.base import BasePlugin, PreToolCallDecision
from axc_agent_engine.plugins.builtin.config_schemas import HUMAN_IN_THE_LOOP_CONFIG_SCHEMA
from axc_agent_engine.plugins.builtin.declarations import (
	CAPABILITY_DECLARATIONS,
	TOOL_DECLARATIONS,
	TOOL_DESCRIPTIONS,
)
from axc_agent_engine.plugins.builtin.risk_guard.plugin import classify_risk
from axc_agent_engine.tools.runtime import FilePreviewError, ToolCallRuntime, preview_file_changes
from axc_agent_engine.tools.tool_output import ToolOutput

if TYPE_CHECKING:
	from axc_agent_engine.core.context import ExecutionContext
	from axc_agent_engine.plugins.context import PluginContext


class HumanInTheLoopPlugin(BasePlugin):
	"""Pause high-risk tool calls for external approval. 拦截危险工具调用并等待外部审批。"""

	name = "human_in_the_loop"
	display_name = "人工审批"
	priority = 8
	version = "1.0.0"
	config_schema = HUMAN_IN_THE_LOOP_CONFIG_SCHEMA
	tool_declarations = TOOL_DECLARATIONS["human_in_the_loop"]
	capability_declarations = CAPABILITY_DECLARATIONS["human_in_the_loop"]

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
		if tool_name == "reconcile_task":
			from axc_agent_engine.tasks.reconciliation_tool import preview_reconciliation

			_invocation(exec_ctx).reconciliation_preview = await preview_reconciliation(exec_ctx, arguments)
		if tool_name in self._auto_approve_tools:
			return True, arguments
		risk = classify_risk(tool_name, arguments, static_risk=tool.risk_level)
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
		file_changes = await preview_file_changes(exec_ctx, arguments)
		fields = {
			"tool_name": tool_name,
			"arguments": arguments,
			"risk_level": risk,
			"file_changes": file_changes,
			"reconciliation": _invocation(exec_ctx).reconciliation_preview,
		}
		try:
			response = await channel.request("approval_request", fields, self._timeout)
			return self._approval_decision(exec_ctx, tool_name, arguments, response)
		except TimeoutError:
			return PreToolCallDecision(
				False, arguments, self.name, f"等待人工审批超时({self._timeout}s)", "tool.rejected_by_human_in_the_loop"
			)

	def _approval_decision(self, ctx: "ExecutionContext", name: str, arguments: dict, response: dict):
		if response["approved"]:
			if name == "reconcile_task":
				from axc_agent_engine.tasks.contracts import ReconciliationApproval

				_invocation(ctx).reconciliation_approval = ReconciliationApproval(
					status="approved", request_id=response["request_id"]
				)
			return True, arguments
		reason = response.get("reason") or "人工审批拒绝"
		if name == "reconcile_task":
			reason = f"用户拒绝了核对结论：{reason}"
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
			response = await channel.request("question", {"question": question, "options": options}, self._timeout)
			return ToolOutput.json_output({"answer": response["answer"]}, summary=f"用户回复：{response['answer']}")
		except TimeoutError:
			return ToolOutput.error(f"Waiting for user reply timeout ({self._timeout}s)")


def _risk_level(risk_name: str) -> int:
	levels = {"safe": 0, "moderate": 1, "dangerous": 2, "blocked": 3}
	return levels.get(risk_name, 0)


def _invocation(ctx: "ExecutionContext") -> ToolCallRuntime:
	metadata = ctx.runtime.plugin_states.get("_tool_runtime_contexts", {}).get(id(asyncio.current_task()))
	if metadata is None:
		raise FilePreviewError("Tool approval requires an active invocation")
	return metadata["runtime"]

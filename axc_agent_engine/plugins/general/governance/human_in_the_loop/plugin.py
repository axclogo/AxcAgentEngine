"""Approve tools and ask questions through paired interactions. 通过成对交互审批工具和向用户提问。"""

import asyncio
import json
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from axc_agent_engine.extensions.base import BasePlugin, PreToolCallDecision
from axc_agent_engine.extensions.errors import ConfigError
from axc_agent_engine.extensions.interaction import InteractionReply
from axc_agent_engine.extensions.risk import RISK_CLASSIFIER
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_call import TOOL_PREVIEW, FilePreviewError, ToolCallRuntime
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.kernel import load_manifest
from axc_agent_engine.plugins.general.governance.human_in_the_loop.config_schema import HUMAN_IN_THE_LOOP_CONFIG_SCHEMA
from axc_agent_engine.plugins.general.governance.human_in_the_loop.declarations import (
	CAPABILITY_DECLARATIONS,
	TOOL_DECLARATIONS,
)

if TYPE_CHECKING:
	from axc_agent_engine.extensions.context import PluginContext
	from axc_agent_engine.extensions.execution import ExecutionContext

_ASK_HUMAN_TOOL_TIMEOUT_GRACE = 1.0


class HumanInTheLoopPlugin(BasePlugin):
	"""Pause high-risk tool calls for external approval. 拦截危险工具调用并等待外部审批。"""

	category = "capability"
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
		self._set_declaration_context(config)
		self._risk_threshold = config.get("risk_threshold", "dangerous")
		self._approval_timeout = _positive_timeout(config.get("approval_timeout", 300), "approval_timeout")
		self._ask_human_timeout = _positive_timeout(config.get("ask_human_timeout", 60), "ask_human_timeout")
		self._auto_approve_tools = set(config.get("auto_approve", []))
		self._enable_ask_human = config.get("ask_human", True)
		self_check = config.get("self_check", {})
		if not isinstance(self_check, dict):
			raise ConfigError("human_in_the_loop.self_check must be an object")
		self._self_check_enabled = self_check.get("enabled", False)
		guideline = self_check.get("guideline", "")
		if type(self._self_check_enabled) is not bool or not isinstance(guideline, str):
			raise ConfigError("human_in_the_loop.self_check requires boolean enabled and string guideline")
		if self._self_check_enabled and not guideline.strip():
			raise ConfigError("human_in_the_loop.self_check.guideline is required when self-check is enabled")
		self._self_check_guideline = guideline

	def get_tools(self) -> list[ToolDefinition]:
		"""Expose human interaction tools owned by this plugin. 提供此插件管理的人工交互工具。"""
		if not self._enable_ask_human:
			return []
		return [
			ToolDefinition.from_declaration(
				TOOL_DECLARATIONS[0],
				ToolExecution(
					execute=self._ask_human,
					timeout=self._ask_human_timeout + _ASK_HUMAN_TOOL_TIMEOUT_GRACE,
				),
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
		risk = exec_ctx.services.require(RISK_CLASSIFIER)(
			tool_name, arguments, static_risk=_invocation(exec_ctx).effective_risk_level
		)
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
		runtime = _invocation(exec_ctx)
		required = self._requires_self_check(runtime)
		pending = required and self._approval_pending(exec_ctx, tool_name, arguments)
		if pending and not runtime.explanation.strip():
			return self._self_check_decision(arguments, explanation_required=True)
		file_changes = await exec_ctx.services.require(TOOL_PREVIEW)(exec_ctx, arguments)
		fields = {
			"tool_name": tool_name,
			"arguments": arguments,
			"risk_level": risk,
			"file_changes": file_changes,
			"explanation": runtime.explanation if pending else "",
			"self_checked": pending,
			**runtime.approval_preview,
		}
		try:
			response = await channel.request_interaction("approval_request", fields, self._approval_timeout)
			return self._approval_decision(exec_ctx, arguments, response, pending)
		except TimeoutError:
			return PreToolCallDecision(
				False,
				arguments,
				self.name,
				f"等待人工审批超时({self._approval_timeout}s)",
				"tool.rejected_by_human_in_the_loop",
			)

	def _approval_decision(
		self, ctx: "ExecutionContext", arguments: dict, response: InteractionReply, self_checked: bool
	):
		required = self._requires_self_check(_invocation(ctx))
		source = response.get("decision_source")
		if required and source is None:
			return PreToolCallDecision(
				False,
				arguments,
				self.name,
				"审批回复必须注明 decision_source",
				"tool.approval_decision_source_required",
			)
		if response.get("self_check_required"):
			if not required:
				return PreToolCallDecision(
					False, arguments, self.name, "本次调用不要求人工交互自检", "tool.self_check_disabled"
				)
			if source != "strategy":
				return PreToolCallDecision(
					False, arguments, self.name, "要求自检只能由策略回复", "tool.self_check_decision_source_required"
				)
			self._mark_approval_pending(ctx, _invocation(ctx).name, arguments)
			return self._self_check_decision(arguments)
		if required and source == "human" and not self_checked:
			self._mark_approval_pending(ctx, _invocation(ctx).name, arguments)
			return self._self_check_decision(arguments)
		if response["approved"]:
			from axc_agent_engine.extensions.approval import ToolApproval

			self._clear_approval_pending(ctx, _invocation(ctx).name, arguments)
			_invocation(ctx).approval = ToolApproval(status="approved", request_id=response["request_id"])
			return True, arguments
		reason = response.get("reason") or "人工审批拒绝"
		return PreToolCallDecision(False, arguments, self.name, reason, "tool.rejected_by_human_in_the_loop")

	def _requires_self_check(self, runtime: ToolCallRuntime) -> bool:
		return self._self_check_enabled and runtime.initiator != "human"

	def _self_check_state(self, ctx: "ExecutionContext") -> dict:
		state = ctx.get_plugin_state(self.name, dict)
		state.setdefault("question_tokens", {})
		state.setdefault("approval_pending", {})
		return state

	def _approval_pending(self, ctx: "ExecutionContext", tool_name: str, arguments: dict) -> bool:
		return self._approval_key(tool_name, arguments) in self._self_check_state(ctx)["approval_pending"]

	def _mark_approval_pending(self, ctx: "ExecutionContext", tool_name: str, arguments: dict) -> None:
		self._self_check_state(ctx)["approval_pending"][self._approval_key(tool_name, arguments)] = True

	def _clear_approval_pending(self, ctx: "ExecutionContext", tool_name: str, arguments: dict) -> None:
		self._self_check_state(ctx)["approval_pending"].pop(self._approval_key(tool_name, arguments), None)

	@staticmethod
	def _approval_key(tool_name: str, arguments: dict) -> str:
		return json.dumps([tool_name, arguments], ensure_ascii=False, sort_keys=True, separators=(",", ":"))

	def _self_check_decision(self, arguments: dict, *, explanation_required: bool = False) -> PreToolCallDecision:
		code = "tool.self_check_explanation_required" if explanation_required else "tool.self_check_required"
		instruction = (
			"重新发起前必须在回复中写清要做什么、为什么、有什么影响；说明为空时不会请求审批。"
			if explanation_required
			else "请按准则自检，在回复中写清要做什么、为什么、有什么影响，然后使用相同工具和参数重新发起。"
		)
		reason = f"这次调用需要人工审批。{instruction}\n询问准则：\n{self._self_check_guideline}"
		return PreToolCallDecision(
			False, arguments, self.name, reason, code, {"correctable": True, "guideline": self._self_check_guideline}
		)

	async def _ask_human(self, args: dict, context: dict) -> ToolOutput:
		question = args.get("question", "")
		options = args.get("options", [])
		if not question.strip():
			return _tool_error("question cannot be empty", "tool.invalid_arguments")
		exec_ctx = context.get("exec_ctx")
		if self._question_requires_self_check(context, exec_ctx):
			token = args.get("self_check_token")
			if token is None:
				return self._question_self_check(exec_ctx, question, options)
			if not self._consume_question_token(exec_ctx, token, question, options):
				return _tool_error("自检编号无效、已使用或不属于本次运行", "tool.invalid_self_check_token")
		channel = context.get("interaction_channel")
		if channel is None:
			return _tool_error("当前运行环境没有配置人工交互通道", "tool.interaction_channel_required")
		try:
			response = await channel.request_interaction(
				"question", {"question": question, "options": options}, self._ask_human_timeout
			)
			return ToolOutput.json_output({"answer": response["answer"]}, summary=f"用户回复：{response['answer']}")
		except TimeoutError:
			return self._human_timeout_output(question)

	def _question_requires_self_check(self, context: dict, exec_ctx: "ExecutionContext | None") -> bool:
		if not self._self_check_enabled or context.get("initiator") == "human":
			return False
		return exec_ctx is None or exec_ctx.state.metadata.get("invocation_initiator") != "human"

	def _question_self_check(self, ctx: "ExecutionContext | None", question: str, options: list[str]) -> ToolOutput:
		if ctx is None:
			return _tool_error("人工交互自检要求活动执行上下文", "tool.self_check_context_required")
		token = uuid4().hex
		self._self_check_state(ctx)["question_tokens"][token] = {"question": question, "options": list(options)}
		guidance = (
			f"请先按本 Agent 的询问准则自检，确认无误后带 self_check_token 重新调用 ask_human。\n"
			f"本次自检编号：{token}\n询问准则：\n{self._self_check_guideline}"
		)
		return ToolOutput.json_output(
			{
				"status": "self_check_required",
				"guideline": self._self_check_guideline,
				"self_check_token": token,
				"question": question,
				"options": options,
			},
			summary="ask_human 需要先完成人工交互自检",
			llm_view=guidance,
		).with_metadata({"durable": True, "durable_summary": guidance, "status": "self_check_required"})

	def _consume_question_token(
		self, ctx: "ExecutionContext | None", token: object, question: str, options: list[str]
	) -> bool:
		if ctx is None or not isinstance(token, str):
			return False
		tokens = self._self_check_state(ctx)["question_tokens"]
		pending = tokens.get(token)
		if pending is None or pending != {"question": question, "options": list(options)}:
			return False
		tokens[token] = True
		return True

	def _human_timeout_output(self, question: str) -> ToolOutput:
		"""Return durable guidance after an unanswered question expires. 提问超时后返回可持久化的跳过指引。"""
		guidance = (
			f"人工应答等待已超时（{self._ask_human_timeout} 秒），待确认问题：{question}\n"
			"将依赖该回答的事项视为已跳过；不要猜测答案或立即重复询问。继续完成不依赖该回答的工作，"
			"并在最终汇报中单独列出该问题以及因此未处理的内容。"
		)
		return ToolOutput(
			content={
				"status": "skipped",
				"reason": "human_unavailable",
				"question": question,
				"waited_seconds": self._ask_human_timeout,
			},
			content_type="json",
			summary=f"人工应答超时，已跳过待确认事项：{question}",
			llm_view=guidance,
			metadata={
				"durable": True,
				"durable_summary": guidance,
				"status": "skipped",
				"reason": "human_unavailable",
			},
		)


def _tool_error(message: str, code: str) -> ToolOutput:
	return ToolOutput(content=message, content_type="error", is_error=True, metadata={"error_code": code})


def _positive_timeout(value: object, name: str) -> float:
	"""Validate a positive numeric timeout. 校验正数超时值。"""
	if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
		raise ValueError(f"{name} must be a positive number")
	return float(value)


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

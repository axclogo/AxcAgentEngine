"""Agent-scoped human interaction self-check protocols. Agent 作用域内的人工交互自检协议。"""

import asyncio

import pytest

from axc_agent_engine.extensions.errors import ConfigError
from axc_agent_engine.extensions.tool_call import ToolCallRuntime
from axc_agent_engine.plugins.general.governance.human_in_the_loop.plugin import HumanInTheLoopPlugin
from axc_agent_engine.plugins.runtime.tool_runtime.tools.runtime import (
	pop_current_tool_runtime,
	push_current_tool_runtime,
)
from tests.interaction_fixtures import interaction_channel, no_interaction
from tests.runtime_host import runtime_context
from tests.tooling import declared_tool


def test_self_check_configuration_is_exposed_without_a_preset_guideline():
	plugin = HumanInTheLoopPlugin()
	schema = plugin.config_schema
	field = next(item for item in schema.fields if item.key == "self_check")
	assert field.type == "object" and field.default == {}
	children = {item.key: item for item in field.children}
	assert children["enabled"].default is False
	assert children["guideline"].default == ""


def self_check_plugin(guideline="先查清事实，再决定是否需要询问。", **config):
	plugin = HumanInTheLoopPlugin()
	plugin.initialize({"approval_timeout": 1, "self_check": {"enabled": True, "guideline": guideline}, **config}, None)
	return plugin


def approval_context():
	ctx = runtime_context()
	ctx.runtime.interaction_channel = interaction_channel()
	return ctx


async def approval_call(plugin, ctx, name, arguments, *, explanation="", initiator="agent"):
	runtime = ToolCallRuntime(
		name=name,
		arguments=arguments,
		tool_call_id="call",
		actor="agent",
		session_id="",
		tool_def=declared_tool(name=name, display_name=name, risk_level="dangerous"),
		initiator=initiator,
		explanation=explanation,
	)
	key = push_current_tool_runtime(ctx, runtime)
	try:
		return await plugin.pre_tool_call(ctx, name, arguments)
	finally:
		pop_current_tool_runtime(ctx, key)


async def test_question_self_check_returns_agent_guideline_and_consumes_token_once():
	plugin = self_check_plugin()
	ctx = runtime_context()
	channel = interaction_channel()
	context = {"interaction_channel": channel, "exec_ctx": ctx, "initiator": "agent"}
	first = await plugin._ask_human({"question": "Continue?", "options": ["yes", "no"]}, context)
	assert first.content["status"] == "self_check_required"
	assert first.content["guideline"] in first.context_view()
	assert first.content["self_check_token"] in first.context_view()
	assert first.content["question"] == "Continue?"
	assert await no_interaction(channel)
	token = first.content["self_check_token"]
	changed = await plugin._ask_human({"question": "Different?", "self_check_token": token}, context)
	assert changed.is_error and changed.metadata["error_code"] == "tool.invalid_self_check_token"
	pending = asyncio.create_task(
		plugin._ask_human({"question": "Continue?", "options": ["yes", "no"], "self_check_token": token}, context)
	)
	request = await anext(channel)
	assert request["type"] == "question" and request["question"] == "Continue?"
	channel.reply_to_request(request["request_id"], reply={"answer": "yes"})
	assert (await pending).content["answer"] == "yes"
	reused = await plugin._ask_human({"question": "Continue?", "self_check_token": token}, context)
	assert reused.is_error and reused.metadata["error_code"] == "tool.invalid_self_check_token"
	assert await no_interaction(channel)


async def test_question_tokens_are_run_scoped_and_guidelines_are_per_agent():
	first = self_check_plugin("Agent A guideline")
	second = self_check_plugin("Agent B guideline")
	channel_a, channel_b = interaction_channel(), interaction_channel()
	result_a = await first._ask_human(
		{"question": "A?"}, {"interaction_channel": channel_a, "exec_ctx": runtime_context(), "initiator": "agent"}
	)
	result_b = await second._ask_human(
		{"question": "B?"}, {"interaction_channel": channel_b, "exec_ctx": runtime_context(), "initiator": "agent"}
	)
	assert result_a.content["guideline"] == "Agent A guideline"
	assert result_b.content["guideline"] == "Agent B guideline"
	cross_run = await second._ask_human(
		{"question": "A?", "self_check_token": result_a.content["self_check_token"]},
		{"interaction_channel": channel_b, "exec_ctx": runtime_context(), "initiator": "agent"},
	)
	assert cross_run.is_error and cross_run.metadata["error_code"] == "tool.invalid_self_check_token"


def test_enabled_self_check_requires_nonblank_guideline():
	with pytest.raises(ConfigError, match="guideline"):
		self_check_plugin("   ")
	with pytest.raises(ConfigError, match="self_check"):
		HumanInTheLoopPlugin().initialize({"self_check": []}, None)


@pytest.mark.parametrize("tool_name", ["shell", "reconcile_task"])
async def test_approval_self_check_round_trip_carries_explanation(tool_name):
	plugin = self_check_plugin()
	ctx = approval_context()
	channel = ctx.runtime.interaction_channel
	arguments = {"command": "deploy"}
	pending = asyncio.create_task(approval_call(plugin, ctx, tool_name, arguments))
	request = await anext(channel)
	assert request["self_checked"] is False and request["explanation"] == ""
	channel.reply_to_request(
		request["request_id"], reply={"approved": False, "self_check_required": True, "decision_source": "strategy"}
	)
	assert await anext(channel) == {
		"type": "request_closed",
		"request_id": request["request_id"],
		"reason": "self_check_required",
	}
	decision = await pending
	assert not decision.allowed and decision.code == "tool.self_check_required"
	assert "先查清事实" in decision.reason and decision.details["correctable"]
	empty = await approval_call(plugin, ctx, tool_name, arguments)
	assert not empty.allowed and empty.code == "tool.self_check_explanation_required"
	assert await no_interaction(channel)
	explanation = "部署修复版本，因为当前版本无法启动，影响是服务会短暂重启。"
	pending = asyncio.create_task(approval_call(plugin, ctx, tool_name, arguments, explanation=explanation))
	request = await anext(channel)
	assert request["self_checked"] is True and request["explanation"] == explanation
	channel.reply_to_request(request["request_id"], reply={"approved": True, "decision_source": "human"})
	assert await pending == (True, arguments)


async def test_self_check_request_requires_strategy_decision_source():
	plugin = self_check_plugin()
	ctx = approval_context()
	channel = ctx.runtime.interaction_channel
	pending = asyncio.create_task(approval_call(plugin, ctx, "shell", {"command": "one"}))
	request = await anext(channel)
	channel.reply_to_request(request["request_id"], reply={"approved": False, "self_check_required": True})
	decision = await pending
	assert not decision.allowed and decision.code == "tool.approval_decision_source_required"
	assert await anext(channel) == {
		"type": "request_closed",
		"request_id": request["request_id"],
		"reason": "self_check_required",
	}


async def test_human_approval_rejects_unchecked_request_but_strategy_may_approve():
	plugin = self_check_plugin()
	ctx = approval_context()
	channel = ctx.runtime.interaction_channel
	pending = asyncio.create_task(approval_call(plugin, ctx, "shell", {"command": "one"}))
	request = await anext(channel)
	channel.reply_to_request(request["request_id"], reply={"approved": True, "decision_source": "human"})
	decision = await pending
	assert not decision.allowed and decision.code == "tool.self_check_required"
	pending = asyncio.create_task(approval_call(plugin, ctx, "shell", {"command": "two"}))
	request = await anext(channel)
	channel.reply_to_request(request["request_id"], reply={"approved": True, "decision_source": "strategy"})
	assert await pending == (True, {"command": "two"})


async def test_blank_question_is_a_tool_error_before_channel_validation():
	plugin = self_check_plugin()
	result = await plugin._ask_human({"question": "   "}, {"interaction_channel": interaction_channel()})
	assert result.is_error and result.metadata["error_code"] == "tool.invalid_arguments"


async def test_auto_approval_and_manual_calls_bypass_self_check():
	plugin = self_check_plugin(auto_approve=["shell"])
	ctx = approval_context()
	assert await approval_call(plugin, ctx, "shell", {"command": "auto"}) == (True, {"command": "auto"})
	assert await no_interaction(ctx.runtime.interaction_channel)
	manual = self_check_plugin()
	pending = asyncio.create_task(approval_call(manual, ctx, "shell", {"command": "manual"}, initiator="human"))
	request = await anext(ctx.runtime.interaction_channel)
	assert request["self_checked"] is False
	ctx.runtime.interaction_channel.reply_to_request(
		request["request_id"], reply={"approved": True, "decision_source": "human"}
	)
	assert await pending == (True, {"command": "manual"})
	channel = interaction_channel()
	pending = asyncio.create_task(
		manual._ask_human(
			{"question": "Manual?", "self_check_token": "invalid"},
			{"interaction_channel": channel, "exec_ctx": ctx, "initiator": "human"},
		)
	)
	request = await anext(channel)
	assert request["type"] == "question" and request["question"] == "Manual?"
	channel.reply_to_request(request["request_id"], reply={"answer": "yes"})
	assert (await pending).content["answer"] == "yes"

import asyncio

import pytest

from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.interaction import InteractionRequestClosedError
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.general.governance.human_in_the_loop.plugin import HumanInTheLoopPlugin, _risk_level
from axc_agent_engine.plugins.general.integration.hooks.plugin import HooksPlugin, _safe_eval_condition
from tests.interaction_fixtures import interaction_channel
from tests.runtime_host import runtime_context


async def test_hooks_pre_tool_transform_reject_and_llm_filters():
	plugin = HooksPlugin()
	plugin.initialize(
		{
			"rules": [
				{
					"event": "pre_tool_call",
					"condition": "tool_name == 'write'",
					"action": "transform",
					"params": {"set": {"safe": True}},
				},
				{
					"event": "pre_tool_call",
					"condition": "arguments.get('block') == True",
					"action": "reject",
					"params": {"message": "no"},
				},
				{"event": "pre_llm_call", "action": "inject", "params": {"content": "ctx"}},
				{"event": "pre_llm_call", "action": "filter_tools", "params": {"allowed": ["keep"]}},
			]
		},
		None,
	)
	allowed, args = await plugin.pre_tool_call(runtime_context(), "write", {"x": 1})
	assert allowed is True
	assert args["safe"] is True
	decision = await plugin.pre_tool_call(runtime_context(), "read", {"block": True})
	assert not decision.allowed
	messages, tools = plugin.pre_llm_call(
		runtime_context(),
		[{"role": "user", "content": "hi"}],
		[{"function": {"name": "keep"}}, {"function": {"name": "drop"}}],
	)
	assert messages[-1]["content"] == "ctx"
	assert len(tools) == 1


async def test_hooks_notify_error_plan_step_and_post_tool():
	payloads = []
	plugin = HooksPlugin()
	plugin.initialize(
		{
			"rules": [
				{"event": "on_error", "action": "notify", "params": {"callback": payloads.append}},
				{"event": "on_plan_created", "action": "notify", "params": {"callback": payloads.append}},
				{"event": "on_step_completed", "action": "notify", "params": {"callback": payloads.append}},
				{"event": "post_tool_call", "condition": "result.startswith('ok')", "action": "log"},
			]
		},
		None,
	)
	await plugin.on_error(runtime_context(), RuntimeError("boom"))
	await plugin.on_plan_created(runtime_context(), {"goal": "g"})
	await plugin.on_step_completed(runtime_context(), {"step_id": 1})
	out = await plugin.post_tool_call(runtime_context(), "t", {}, ToolOutput("ok result"), 3)
	assert out.content == "ok result"
	assert [p["event"] for p in payloads] == ["on_error", "on_plan_created", "on_step_completed"]


async def test_hooks_fail_fast_notify_and_condition_edges():
	plugin = HooksPlugin()
	plugin.initialize(
		{
			"rules": [
				{"event": "pre_llm_call", "condition": "False", "action": "inject", "params": {"content": "hidden"}},
				{"event": "on_error", "action": "log"},
				{"event": "on_plan_created", "action": "log"},
				{"event": "on_step_completed", "action": "log"},
				{"event": "post_tool_call", "condition": "False", "action": "log"},
			]
		},
		None,
	)
	messages, tools = plugin.pre_llm_call(runtime_context(), [{"role": "user", "content": "x"}], [])
	assert messages == [{"role": "user", "content": "x"}]
	assert tools == []
	await plugin.on_error(runtime_context(), RuntimeError("boom"))
	await plugin.on_plan_created(runtime_context(), {})
	await plugin.on_step_completed(runtime_context(), {})
	assert await plugin.post_tool_call(runtime_context(), "tool", {}, ToolOutput.text("ok"), 1)

	bad = HooksPlugin()
	with pytest.raises(ValueError, match="requires params.callback"):
		bad.initialize({"rules": [{"event": "on_error", "action": "notify"}]}, None)
	for rule in [
		"bad(",
		"eval('x')",
		"x.y = 1",
	]:
		with pytest.raises(ValueError):
			HooksPlugin().initialize({"rules": [{"event": "pre_tool_call", "condition": rule}]}, None)
	with pytest.raises(ValueError, match="rule must be an object"):
		HooksPlugin().initialize({"rules": ["bad"]}, None)


def test_safe_eval_condition_supported_and_rejected_paths():
	assert _safe_eval_condition(
		"tool_name.startswith('r') and arguments['x'] in [1, 2]", {"tool_name": "read", "arguments": {"x": 1}}
	)
	assert _safe_eval_condition("not False", {})
	with pytest.raises(ValueError, match="too long"):
		_safe_eval_condition("x" * 501, {})
	with pytest.raises(ValueError, match="evaluation failed"):
		_safe_eval_condition("bad(", {})
	with pytest.raises(TypeError, match="unsupported type"):
		_safe_eval_condition("obj == 1", {"obj": object()})


async def test_hitl_tools_auto_approval_reject_and_ask_human():
	plugin = HumanInTheLoopPlugin()
	plugin.initialize({"ask_human": False}, None)
	assert plugin.get_tools() == []

	plugin.initialize({"auto_approve": ["safe_tool"], "approval_timeout": 0.01}, None)
	allowed, _ = await _hitl_call(plugin, runtime_context(), "safe_tool", {})
	assert allowed is True

	ctx = runtime_context()
	decision = await _hitl_call(plugin, ctx, "shell_command", {"command": "rm -rf /"})
	assert not decision.allowed

	channel = interaction_channel()
	task = asyncio.create_task(
		plugin._ask_human(
			{"question": "Continue?", "options": ["yes", "no"]},
			{"interaction_channel": channel},
		)
	)
	request = await anext(channel)
	assert request["type"] == "question" and request["options"] == ["yes", "no"]
	channel.reply_to_request(request["request_id"], reply={"answer": "yes"})
	assert (await task).content["answer"] == "yes"
	assert (await plugin._ask_human({}, {})).is_error
	assert (await plugin._ask_human({"question": "q"}, {})).is_error
	assert decision.reason == "当前运行环境没有配置人工交互通道"
	assert _risk_level("dangerous") == 2


async def test_hitl_channel_approval_response():
	plugin = HumanInTheLoopPlugin()
	plugin.initialize({"approval_timeout": 1}, None)
	ctx = runtime_context()
	ctx.runtime.interaction_channel = interaction_channel()
	task = asyncio.create_task(_hitl_call(plugin, ctx, "shell_command", {"command": "rm file"}))
	request = await anext(ctx.runtime.interaction_channel)
	assert request["type"] == "approval_request"
	ctx.runtime.interaction_channel.reply_to_request(request["request_id"], reply={"approved": True})
	allowed, _ = await task
	assert allowed is True
	with pytest.raises(InteractionRequestClosedError):
		ctx.runtime.interaction_channel.reply_to_request(request["request_id"], reply={"approved": True})


async def test_hitl_rejection_and_timeout_close_requests():
	plugin = HumanInTheLoopPlugin()
	plugin.initialize({"approval_timeout": 0.01}, None)
	ctx = runtime_context()
	ctx.runtime.interaction_channel = interaction_channel()
	decision = await _hitl_call(plugin, ctx, "shell_command", {"command": "rm -rf /"})
	assert not decision.allowed and decision.code == "tool.rejected_by_human_in_the_loop"
	request = await anext(ctx.runtime.interaction_channel)
	assert await anext(ctx.runtime.interaction_channel) == {
		"type": "request_closed",
		"request_id": request["request_id"],
		"reason": "timeout",
	}
	with pytest.raises(InteractionRequestClosedError):
		ctx.runtime.interaction_channel.reply_to_request(request["request_id"], reply={"approved": True})
	plugin.initialize({"approval_timeout": 1}, None)
	task = asyncio.create_task(_hitl_call(plugin, ctx, "shell_command", {"command": "rm file"}))
	request = await anext(ctx.runtime.interaction_channel)
	ctx.runtime.interaction_channel.reply_to_request(request["request_id"], reply={"approved": False, "reason": "no"})
	decision = await task
	assert not decision.allowed and decision.reason == "no"


async def test_hitl_ask_human_timeout():
	plugin = HumanInTheLoopPlugin()
	plugin.initialize({"ask_human_timeout": 0.01}, None)
	channel = interaction_channel()
	result = await plugin._ask_human({"question": "Continue?"}, {"interaction_channel": channel})
	assert not result.is_error
	assert result.content == {
		"status": "skipped",
		"reason": "human_unavailable",
		"question": "Continue?",
		"waited_seconds": 0.01,
	}
	assert result.is_durable()
	assert "继续完成不依赖该回答的工作" in result.context_view()
	request = await anext(channel)
	assert request["question"] == "Continue?"
	assert await anext(channel) == {"type": "request_closed", "request_id": request["request_id"], "reason": "timeout"}


async def test_approval_rejects_text_false_at_host_boundary():
	plugin = HumanInTheLoopPlugin()
	plugin.initialize({"approval_timeout": 1}, None)
	ctx = runtime_context()
	ctx.runtime.interaction_channel = interaction_channel()
	task = asyncio.create_task(_hitl_call(plugin, ctx, "shell_command", {"command": "rm file"}))
	request = await anext(ctx.runtime.interaction_channel)
	with pytest.raises(InvalidArgumentError):
		ctx.runtime.interaction_channel.reply_to_request(request["request_id"], reply={"approved": "false"})
	ctx.runtime.interaction_channel.reply_to_request(request["request_id"], reply={"approved": False})
	assert not (await task).allowed
	assert await _hitl_call(plugin, ctx, "get_time", {}) == (True, {})


async def _hitl_call(plugin: HumanInTheLoopPlugin, ctx: ExecutionContext, name: str, args: dict) -> object:
	from axc_agent_engine.extensions.schema import ToolDefinition
	from axc_agent_engine.extensions.tool_call import ToolCallRuntime
	from axc_agent_engine.plugins.runtime.tool_runtime.tools.runtime import (
		pop_current_tool_runtime,
		push_current_tool_runtime,
	)

	runtime = ToolCallRuntime(name, args, "call", "actor", "session", ToolDefinition(name=name, display_name=name))
	key = push_current_tool_runtime(ctx, runtime)
	try:
		return await plugin.pre_tool_call(ctx, name, args)
	finally:
		pop_current_tool_runtime(ctx, key)


from axc_agent_engine.extensions.errors import InvalidArgumentError

"""Auxiliary usage follows its run, including failing hooks. 辅助用量归属对应运行，并覆盖钩子失败。"""

import asyncio
from unittest.mock import AsyncMock

import pytest

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.events import EventType
from axc_agent_engine.extensions.host import HostServices
from axc_agent_engine.extensions.model_calls import auxiliary_text, bind_model_services
from axc_agent_engine.extensions.schema import LLMMessage, LLMResponse, LLMUsage
from axc_agent_engine.plugins.runtime.agent_runtime.plugin_manager import PluginManager
from axc_agent_engine.plugins.runtime.model_runtime.calls import model_run
from tests.engine.test_architecture_regressions import configured
from tests.runtime_host import runtime_context


def provider(content="text", **kwargs):
	return AsyncMock(
		chat=AsyncMock(return_value=LLMResponse(message=LLMMessage(content=content, **kwargs), usage=LLMUsage(7, 3)))
	)


async def test_concurrent_runs_and_nested_contexts_keep_separate_usage():
	async def run(count):
		ctx, child = runtime_context(), runtime_context()
		model = provider()
		with model_run(ctx, PluginManager([])):
			for _ in range(count):
				await auxiliary_text(model, "summary", purpose="test.summary")
				await asyncio.sleep(0)
			with model_run(child, PluginManager([])):
				await auxiliary_text(model, "child", purpose="test.child")
			await auxiliary_text(model, "parent", purpose="test.parent")
		assert ctx.state.total_input_tokens == (count + 1) * 7
		assert child.state.total_input_tokens == 7
		assert ctx.runtime.pending_events[-1].metadata["input_tokens"] == (count + 1) * 7
		with bind_model_services(ctx.services.capabilities):
			await auxiliary_text(model, "outside", purpose="test.host")
		assert ctx.state.total_input_tokens == (count + 1) * 7

	await asyncio.gather(*(run(count) for count in range(1, 10)))


async def test_auxiliary_calls_emit_typed_telemetry_and_propagate_hook_failure():
	ctx, hook = runtime_context(), BasePlugin()
	hook.post_llm_call = AsyncMock(side_effect=RuntimeError("telemetry failed"))
	with model_run(ctx, PluginManager([hook])), pytest.raises(RuntimeError, match="telemetry failed"):
		await auxiliary_text(provider(), "summary", purpose="compression")
	assert (ctx.state.total_input_tokens, ctx.state.total_output_tokens) == (7, 3)
	assert ctx.runtime.pending_events[0].type == EventType.COST_UPDATE
	assert hook.post_llm_call.call_args.args[2]["kind"] == "auxiliary"
	assert hook.post_llm_call.call_args.args[2]["content"] == "text"


@pytest.mark.parametrize("cancelled", [False, True])
async def test_auxiliary_budget_and_cancellation_guard_precede_provider(cancelled):
	ctx, model = runtime_context(), provider()
	ctx.runtime.context_token_budget = 1
	if cancelled:
		ctx.cancel("stopped")
	from axc_agent_engine.extensions.errors import ExecutionCancelledError

	with model_run(ctx, PluginManager([])), pytest.raises(ExecutionCancelledError if cancelled else ValueError):
		await auxiliary_text(model, "long summary request", purpose="summary")
	model.chat.assert_not_awaited()


async def test_invalid_auxiliary_tool_response_cannot_escape_but_usage_is_counted():
	ctx = runtime_context()
	model = provider(tool_calls=[{"id": "unexpected", "function": {"name": "write", "arguments": "{}"}}])
	with model_run(ctx, PluginManager([])), pytest.raises(TypeError, match="tool calls"):
		await auxiliary_text(model, "summary", purpose="summary")
	assert ctx.state.total_input_tokens == 7


async def test_auxiliary_hook_recursion_fails_before_second_request():
	ctx, model, hook = runtime_context(), provider(), BasePlugin()

	async def recurse(*args):
		await auxiliary_text(model, "recursive", purpose="hook")

	hook.post_llm_call = recurse
	with model_run(ctx, PluginManager([hook])), pytest.raises(RuntimeError, match="recurse"):
		await auxiliary_text(model, "summary", purpose="summary")
	assert model.chat.await_count == 1


async def test_execution_end_auxiliary_usage_is_in_terminal_and_checkpoint(tmp_path):
	from axc_agent_engine.adapters.storage.checkpoints import InMemoryCheckpointStore

	store = InMemoryCheckpointStore()
	engine, agent, _ = await configured(tmp_path, services=HostServices(checkpoint_store=store))
	model = provider()

	async def ending(ctx, *args):
		await auxiliary_text(model, "remember", purpose="memory")

	agent._plugin_manager.plugins[-1].on_execution_end = ending
	events = [event async for event in agent.stream_run("go", options=RunOptions(run_id="accounted"))]
	assert events[-1].metadata["usage"]["input_tokens"] == 7
	assert any(event.type == EventType.COST_UPDATE and event.metadata.get("purpose") == "memory" for event in events)
	assert (await store.find_latest_checkpoint("accounted")).state["usage"]["input_tokens"] == 7
	await engine.close()


from axc_agent_engine.extensions.run_request import RunOptions

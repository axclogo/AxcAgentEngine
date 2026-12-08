"""Regression coverage for explicit composition and shutdown boundaries."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from axc_agent_engine.bundles.default import create_host
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.errors import ExecutionCancelledError, PluginInitError, StateConflictError
from axc_agent_engine.extensions.execution import ExecutionConfig, ExecutionContext
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.schema import LLMMessage, LLMResponse, LLMUsage
from axc_agent_engine.kernel import Scope
from axc_agent_engine.plugins.general.reasoning.react.plugin import ReActPlugin
from axc_agent_engine.plugins.runtime.agent_runtime.loader import adopt_plugins
from axc_agent_engine.plugins.runtime.agent_runtime.plugin_manager import PluginManager
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
from axc_agent_engine.plugins.runtime.model_runtime.caller import LLMCaller
from tests.manifests import behavior_manifest


class Provider:
	model = "offline"
	tool_name_mapping = None

	def __init__(self):
		self.started = asyncio.Event()
		self.release = asyncio.Event()
		self.release.set()
		self.calls = 0

	async def chat(self, messages, tools=None, **kwargs):
		self.calls += 1
		self.started.set()
		await self.release.wait()
		return LLMResponse(message=LLMMessage(content="ok"), usage=LLMUsage(3, 2))

	async def stream(self, *args, **kwargs):
		from axc_agent_engine.extensions.schema import LLMStreamChunk

		await self.chat(*args, **kwargs)
		yield LLMStreamChunk(content_delta="ok")


class Resource(BasePlugin):
	category = "capability"
	manifest = behavior_manifest("resource")
	config_schema = config_schema([])

	def __init__(self):
		self.close = AsyncMock()


async def configured(tmp_path, *, registry=None, **options):
	if registry is None:
		registry = PluginRegistry()
		registry.register_plugins([ReActPlugin, Resource])
	path = tmp_path / "explicit.yaml"
	path.write_text(
		"name: worker\nruntime: {strategy: react}\nplugins:\n  react: {enabled: true}\n  resource: {enabled: true}\n"
	)
	engine = create_host(plugin_registry=registry, **options)
	model = Provider()
	agent = await engine.load_agent_template(str(path)).instantiate(models=AgentModels(default=model))
	return engine, agent, model


async def test_close_joins_running_and_queued_runs_before_plugins(tmp_path):
	from axc_agent_engine.extensions.host import ConcurrencyConfig

	engine, agent, model = await configured(tmp_path, concurrency=ConcurrencyConfig(max_concurrent_runs=1))
	resource = next(p for p in agent._plugin_manager.plugins if p.name == "resource")
	model.release.clear()
	first = asyncio.create_task(agent.run("first"))
	await model.started.wait()
	second = asyncio.create_task(agent.run("queued"))
	await asyncio.sleep(0)
	await asyncio.wait_for(engine.close(), 2)
	assert all(
		isinstance(item, ExecutionCancelledError)
		for item in await asyncio.gather(first, second, return_exceptions=True)
	)
	assert model.calls == 1
	resource.close.assert_awaited_once()
	with pytest.raises(RuntimeError, match="closed"):
		await agent.run("after shutdown")
	await engine.close()
	resource.close.assert_awaited_once()


async def test_duplicate_name_never_constructs_second_plugin(tmp_path):
	engine, agent, model = await configured(tmp_path)
	resource = next(p for p in agent._plugin_manager.plugins if p.name == "resource")
	template = engine.load_agent_template(str(tmp_path / "explicit.yaml"))
	with pytest.raises(StateConflictError, match="already loaded"):
		await template.instantiate(models=AgentModels(default=model))
	assert engine.get_agent("worker") is agent
	await engine.close()
	resource.close.assert_awaited_once()
	with pytest.raises(RuntimeError, match="closed"):
		await template.instantiate(models=AgentModels(default=model))


async def test_cleanup_failure_retained_and_retried_without_reclosing_successes(tmp_path):
	engine, agent, _ = await configured(tmp_path)
	resource = next(p for p in agent._plugin_manager.plugins if p.name == "resource")
	resource.close.side_effect = OSError("resource busy")
	with pytest.raises(ExceptionGroup):
		await engine.close()
	assert engine.get_agent("worker") is agent
	assert resource in agent._plugin_manager.plugins
	resource.close.side_effect = None
	await engine.close()
	assert engine.find_agent("worker") is None
	assert resource.close.await_count == 2


async def test_cancelled_close_waiter_does_not_cancel_resource_cleanup(tmp_path):
	engine, agent, _ = await configured(tmp_path)
	started, release = asyncio.Event(), asyncio.Event()
	resource = next(p for p in agent._plugin_manager.plugins if p.name == "resource")

	async def close():
		started.set()
		await release.wait()

	resource.close.side_effect = close
	closing = asyncio.create_task(engine.close())
	await started.wait()
	closing.cancel()
	with pytest.raises(asyncio.CancelledError):
		await closing
	release.set()
	await engine.close()
	resource.close.assert_awaited_once()


async def test_idle_stream_is_joined_without_cancelling_its_consumer(tmp_path):
	engine, agent, _ = await configured(tmp_path)
	stream = agent.stream_run("first")
	await anext(stream)
	await asyncio.wait_for(engine.close(), 2)
	assert asyncio.current_task().cancelling() == 0
	await stream.aclose()


async def test_concurrent_close_waiters_share_cleanup(tmp_path):
	engine, agent, _ = await configured(tmp_path)
	resource = next(p for p in agent._plugin_manager.plugins if p.name == "resource")
	await asyncio.gather(*(engine.close() for _ in range(20)))
	resource.close.assert_awaited_once()


@pytest.mark.parametrize("error", [ValueError("broken"), asyncio.CancelledError("self-cancelled")])
async def test_plugin_cleanup_keeps_dependencies_until_failed_close_recovers(error):
	class DependentResource(Resource):
		manifest = behavior_manifest("dependent", dependencies=("resource",))

	good, bad = Resource(), DependentResource()
	bad.close.side_effect = error
	scope = Scope()
	resources = adopt_plugins([good, bad], scope)
	with pytest.raises(BaseExceptionGroup):
		await resources.close()
	good.close.assert_not_awaited()
	assert resources == [good, bad]
	bad.close.side_effect = None
	await resources.close()
	good.close.assert_awaited_once()
	assert resources == []
	await scope.close()


@pytest.mark.parametrize("configured_plugins", ["{}", "{react: {enabled: false}}"])
async def test_engine_never_imports_or_activates_an_implicit_strategy(tmp_path, configured_plugins):
	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	engine = create_host(plugin_registry=registry)
	path = tmp_path / "empty.yaml"
	path.write_text(f"name: missing\nplugins: {configured_plugins}\n")
	with pytest.raises(PluginInitError, match="strategy"):
		await engine.load_agent_template(str(path)).instantiate(models=AgentModels(default=Provider()))


@pytest.mark.parametrize("in_hook", [False, True])
async def test_schema_budget_checked_after_hooks_before_provider(in_hook):
	tools = [{"type": "function", "function": {"name": "large", "description": "x" * 20000}}]

	class Inflate(BasePlugin):
		category = "capability"
		manifest = behavior_manifest("inflate")

		def pre_llm_call(self, ctx, messages, supplied):
			return messages, tools

	model = Provider()
	ctx = ExecutionContext(config=ExecutionConfig(stream=False))
	ctx.runtime.context_token_budget = 10
	manager = PluginManager([Inflate()] if in_hook else [])
	with pytest.raises(ValueError, match="context window"):
		await LLMCaller(model, None, manager).call(ctx, [{"role": "user", "content": "hi"}], None if in_hook else tools)
	assert model.calls == 0


async def test_shutdown_joins_generic_host_operation_before_plugin_close(tmp_path):
	engine, agent, _ = await configured(tmp_path)
	resource = next(p for p in agent._plugin_manager.plugins if p.name == "resource")
	resource.host_operations = ("refresh_index",)
	resource.exclusive_host_operations = ("refresh_index",)
	entered, stopped = asyncio.Event(), asyncio.Event()

	async def operation(name, ctx):
		try:
			entered.set()
			await asyncio.Future()
		finally:
			stopped.set()

	async def closing():
		assert stopped.is_set()

	resource.call_host_operation = operation
	resource.close = closing
	pending = asyncio.create_task(agent._call_host_operation("refresh_index", "s"))
	await entered.wait()
	with pytest.raises(RuntimeError, match="busy"):
		await agent._call_host_operation("refresh_index", "s")
	await asyncio.wait_for(engine.close(), 2)
	assert isinstance((await asyncio.gather(pending, return_exceptions=True))[0], asyncio.CancelledError)
	with pytest.raises(RuntimeError, match="closed"):
		await agent._call_host_operation("refresh_index", "s")


async def test_self_shutdown_is_rejected_without_closing_other_agents(tmp_path):
	engine, agent, _ = await configured(tmp_path)
	path = tmp_path / "second.yaml"
	path.write_text("name: second\nplugins: {react: {enabled: true}}")
	second = await engine.load_agent_template(str(path)).instantiate(models=AgentModels(default=Provider()))

	async def started(ctx):
		with pytest.raises(RuntimeError, match="own Agent"):
			await engine.close()

	agent._plugin_manager.plugins[-1].on_execution_start = started
	assert await agent.run("self close") == "ok"
	assert await second.run("still open") == "ok"
	await engine.close()


async def test_tool_budget_reservation_drops_optional_history_before_dispatch():
	from axc_agent_engine.extensions.context import PluginContext
	from axc_agent_engine.plugin_support.context_budget import estimate_tokens, message_tokens
	from axc_agent_engine.plugins.general.context.compress.plugin import CompressPlugin

	plugin = CompressPlugin()
	plugin.initialize({"context_window": {"max_input_tokens": 140, "reserve_output_tokens": 10}}, PluginContext())
	tools = [{"type": "function", "function": {"name": "lookup", "description": "x" * 240}}]
	ctx = ExecutionContext()
	ctx.runtime.tool_schema_tokens = estimate_tokens(tools)
	history = [
		{"role": "user", "content": "old" * 85},
		{"role": "assistant", "content": "reply"},
		{"role": "user", "content": "new"},
	]
	actual = await plugin.transform_messages(history, ctx)
	assert sum(message_tokens(m) for m in actual) + estimate_tokens(tools) <= 130
	assert len(actual) < len(history) and actual[-1]["content"] == "new"
	await LLMCaller(Provider(), None, PluginManager([])).call(ctx, actual, tools)


async def test_failed_initialization_reports_both_errors_and_retries_owned_rollback(tmp_path):
	class BadResource(Resource):
		attempts = 0

		def initialize(self, config, ctx):
			raise ValueError("initialization failed")

		def __init__(self):
			pass

		async def close(self):
			type(self).attempts += 1
			if self.attempts == 1:
				raise OSError("cleanup failed")

	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, BadResource])
	engine = create_host(plugin_registry=registry)
	path = tmp_path / "broken.yaml"
	path.write_text("name: broken\nplugins: {react: {enabled: true}, resource: {enabled: true}}")
	with pytest.raises(ExceptionGroup, match="initialization and rollback") as error:
		await engine.load_agent_template(str(path)).instantiate(models=AgentModels(default=Provider()))
	assert isinstance(error.value.exceptions[0], PluginInitError)
	assert engine.list_agents() == [] and len(engine._pending_plugin_closes) == 1
	await asyncio.gather(*(engine.close() for _ in range(5)))
	assert BadResource.attempts == 2 and not engine._pending_plugin_closes

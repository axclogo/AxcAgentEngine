"""Runtime providers are explicit, replaceable and scoped. 运行时提供者显式、可替换并有隔离作用域。"""

from collections import Counter
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from axc_agent_engine.bundles.default import (
	create_agent,
	create_host,
	create_runtime_kernel,
	runtime_plugins,
	runtime_scope,
)
from axc_agent_engine.extensions.agent import AgentDefinition, AgentResources
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.host import HostServices
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.runtime_services import (
	AGENT_FACTORY,
	AGENT_HOST_FACTORY,
	AGENT_LOOKUP,
	TOOL_EXECUTOR,
)
from axc_agent_engine.extensions.schema import LLMMessage, LLMResponse, RuntimeConfig
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.extensions.tool_result import ToolResult
from axc_agent_engine.host import RuntimeInitializationError
from axc_agent_engine.kernel import Kernel, ServiceKey
from axc_agent_engine.plugins.general.reasoning.react.plugin import ReActPlugin
from axc_agent_engine.plugins.general.reasoning.react.turn import ToolCallFlow
from axc_agent_engine.plugins.runtime.agent_runtime.agent import Agent
from axc_agent_engine.plugins.runtime.agent_runtime.host import Host
from axc_agent_engine.plugins.runtime.agent_runtime.plugin_manager import PluginManager
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
from axc_agent_engine.plugins.runtime.session_runtime.messages import MessageStore
from axc_agent_engine.plugins.runtime.tool_runtime.tools.registry import ToolRegistry
from tests.kernel.helpers import make_plugin
from tests.manifests import behavior_manifest


def _custom_host(parent, *, plugin_registry=None, plugins=()):
	with runtime_scope(parent) as kernel:
		host = kernel.require(AGENT_HOST_FACTORY)(kernel=kernel, plugin_registry=plugin_registry)
		kernel.mount_sync(plugins)
		return host


def _capture_factory(key, original, calls):
	def factory(*args, **kwargs):
		calls[key.name] += 1
		return original(*args, **kwargs)

	return factory


def _recording_plugin(plugin, baseline, calls):
	def setup(scope):
		for key in plugin.provides:
			scope.provide(key, _capture_factory(key, baseline.require(key), calls))

	return replace(plugin, setup=setup)


def _template(engine, tmp_path):
	path = tmp_path / "agent.yaml"
	path.write_text("name: test\nplugins:\n  react: {enabled: true}\n")
	return engine.load_agent_template(str(path))


async def test_engine_uses_every_registered_runtime_factory(tmp_path, mock_llm):
	baseline, parent = create_runtime_kernel(), Kernel()
	calls = Counter()
	parent.mount_sync([_recording_plugin(plugin, baseline, calls) for plugin in runtime_plugins()])
	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	engine = _custom_host(parent, plugin_registry=registry)
	agent = await _template(engine, tmp_path).instantiate(models=AgentModels(default=mock_llm))
	assert await agent.run("hello") == "hello"
	for name in ("agent_host", "agent", "executor", "model_caller", "session", "tool_registry", "workflow"):
		assert calls[f"runtime.{name}_factory"] == 1
	await engine.close()
	assert parent.require(AGENT_FACTORY)
	await parent.close()
	await baseline.close()


async def test_explicit_empty_kernel_does_not_install_default_providers():
	kernel = Kernel()
	with pytest.raises(RuntimeInitializationError, match="Missing service: runtime.agent_host_factory") as failure:
		_custom_host(kernel)
	assert isinstance(failure.value.original, LookupError)
	await failure.value.close()
	with pytest.raises(LookupError, match="runtime.agent_factory"):
		kernel.require(AGENT_FACTORY)
	await kernel.close()


async def test_agent_rejects_explicit_incomplete_service_scope(mock_llm):
	kernel = Kernel()
	with pytest.raises(LookupError, match="runtime.executor_factory"):
		Agent(
			[ReActPlugin()],
			definition=AgentDefinition("test", "", "", RuntimeConfig()),
			models=AgentModels(default=mock_llm),
			resources=AgentResources(scope=kernel.scope.child()),
		)
	await kernel.close()


async def test_shared_parent_preserves_host_lookup_and_cleanup_isolation():
	parent = create_runtime_kernel()
	closed = []
	marker = ServiceKey("test.marker")

	def extension(scope):
		lookup = scope.require(AGENT_LOOKUP)
		scope.provide(marker, lookup)
		scope.defer(lambda: closed.append(lookup))

	plugin = make_plugin("extension", extension, provides=(marker,), requires=(AGENT_LOOKUP,))
	first = _custom_host(parent, plugins=(plugin,))
	second = _custom_host(parent, plugins=(plugin,))
	assert first.capabilities.require(marker).__self__ is first
	assert second.capabilities.require(marker).__self__ is second
	await first.close()
	assert len(closed) == 1 and closed[0].__self__ is first
	assert second.capabilities.require(marker).__self__ is second
	assert parent.require(AGENT_FACTORY)
	await second.close()
	await parent.close()
	assert len(closed) == 2


async def test_react_uses_replaced_tool_executor(mock_llm):
	kernel, baseline = Kernel(), create_runtime_kernel()
	tool_provider = next(plugin for plugin in runtime_plugins() if plugin.id == "tool_runtime")
	calls = []

	async def execute(tool_calls, registry, hooks, ctx):
		calls.extend(tool_calls)
		return [ToolResult("call", "remote", {}, output=ToolOutput.text("remote result"))]

	def replace_tools(scope):
		for key in tool_provider.provides:
			scope.provide(key, execute if key == TOOL_EXECUTOR else baseline.require(key))

	plugins = [plugin for plugin in runtime_plugins() if plugin.id != "tool_runtime"]
	kernel.mount_sync(
		[
			*plugins,
			make_plugin(
				"remote_tools",
				replace_tools,
				provides=tool_provider.provides,
			),
		]
	)
	mock_llm.chat = AsyncMock(
		side_effect=[
			LLMResponse(
				message=LLMMessage(
					content="",
					tool_calls=[{"id": "call", "type": "function", "function": {"name": "remote", "arguments": "{}"}}],
				)
			),
			LLMResponse(message=LLMMessage(content="done")),
		]
	)
	agent = create_agent(
		[ReActPlugin()],
		definition=AgentDefinition("test", "", "", RuntimeConfig()),
		models=AgentModels(default=mock_llm),
		kernel=kernel,
	)
	assert await agent.run("run remote") == "done"
	assert calls == [{"id": "call", "name": "remote", "arguments": {}}]
	await agent.close()
	await kernel.close()
	await baseline.close()


async def test_direct_tool_flow_requires_explicit_service_scope():
	flow = ToolCallFlow(ToolRegistry(), PluginManager([]), ExecutionContext(), MessageStore())
	with pytest.raises(ValueError, match="runtime service scope"):
		await flow.run([])


async def test_runtime_factories_reject_non_callable_values():
	kernel = Kernel()
	with pytest.raises(TypeError, match="does not implement"):
		kernel.mount_sync(
			[make_plugin("invalid", lambda scope: scope.provide(AGENT_FACTORY, 1), provides=(AGENT_FACTORY,))]
		)
	await kernel.close()


_RECORD = ServiceKey[list[str]]("test.record")


class _ConsumerPlugin(BasePlugin):
	manifest = behavior_manifest("consumer", requires=(_RECORD,))
	services = (_RECORD,)
	config_schema = config_schema("consumer", "Consumer", "Consumes a service.", [])

	def initialize(self, config, plugin_ctx):
		super().initialize(config, plugin_ctx)
		self.scope = plugin_ctx.capabilities
		self.record = self.scope.require(_RECORD)

	async def close(self):
		assert self.scope.require(_RECORD) is self.record
		self.record.append("agent")


def _record_provider(scope):
	record = []
	scope.provide(_RECORD, record)
	scope.before_close(lambda: record.append("stop"))
	scope.defer(lambda: record.append("provider"))


def _consumer_template(engine, tmp_path):
	path = tmp_path / "consumer.yaml"
	path.write_text("name: consumer\nplugins:\n  react: {enabled: true}\n  consumer: {enabled: true}\n")
	return engine.load_agent_template(str(path))


def _consumer_registry():
	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	registry.register_plugin(_ConsumerPlugin)
	return registry


async def test_parent_shutdown_stops_work_before_agents_and_keeps_services_alive(tmp_path, mock_llm):
	parent = create_runtime_kernel()
	provider = make_plugin("record", _record_provider, provides=(_RECORD,))
	engine = _custom_host(parent, plugins=(provider,), plugin_registry=_consumer_registry())
	agent = await _consumer_template(engine, tmp_path).instantiate(models=AgentModels(default=mock_llm))
	record = engine.capabilities.require(_RECORD)
	await parent.close()
	assert record == ["stop", "agent", "provider"]
	assert engine._closed and engine.list_agents() == []
	with pytest.raises(RuntimeError, match="closed"):
		await agent.run("closed")
	await engine.close()


async def test_consumer_scope_blocks_provider_unmount_until_agent_unloaded(tmp_path, mock_llm):
	provider = make_plugin("record", _record_provider, provides=(_RECORD,))
	engine = create_host(runtime_plugins=(provider,), plugin_registry=_consumer_registry())
	await _consumer_template(engine, tmp_path).instantiate(models=AgentModels(default=mock_llm))
	with pytest.raises(ValueError, match="dependants"):
		await engine._kernel.unmount("record")
	await engine.unload_agent("consumer")
	await engine._kernel.unmount("record")
	await engine.close()


@pytest.mark.parametrize("custom_parent", [False, True])
async def test_failed_sync_composition_retains_retryable_async_cleanup(custom_parent):
	class SetupFailure(Exception):
		pass

	original, calls = SetupFailure("setup stopped"), []

	async def cleanup():
		calls.append("cleanup")
		if len(calls) == 1:
			raise OSError("busy")

	def setup(scope):
		scope.defer(cleanup)
		raise original

	parent = create_runtime_kernel() if custom_parent else None
	with pytest.raises(RuntimeInitializationError) as failure:
		if parent is None:
			create_host(runtime_plugins=(make_plugin("broken", setup),))
		else:
			_custom_host(parent, plugins=(make_plugin("broken", setup),))
	assert failure.value.original is original and calls == []
	with pytest.raises(BaseExceptionGroup, match="Scope cleanup"):
		await failure.value.close()
	await failure.value.close()
	assert calls == ["cleanup", "cleanup"]
	if parent is not None:
		assert parent.require(AGENT_FACTORY)
		await parent.close()


@pytest.mark.parametrize("error_type", [KeyboardInterrupt, SystemExit])
async def test_sync_composition_preserves_termination_and_cleanup_handle(error_type):
	original, closed = error_type("stop"), []

	def setup(scope):
		scope.defer(lambda: closed.append(True))
		raise original

	with pytest.raises(error_type) as failure:
		create_host(runtime_plugins=(make_plugin("stop", setup),))
	assert failure.value is original
	await failure.value.runtime_initialization.close()
	assert closed == [True]


async def test_failed_agent_binding_closes_plugins_before_releasing_consumer_scope(tmp_path, mock_llm):
	class FailingConsumer(_ConsumerPlugin):
		def get_tools(self):
			raise ValueError("binding stopped")

	provider = make_plugin("record", _record_provider, provides=(_RECORD,))
	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	registry.register_plugin(FailingConsumer)
	engine = create_host(runtime_plugins=(provider,), plugin_registry=registry)
	record = engine.capabilities.require(_RECORD)
	with pytest.raises(ValueError, match="binding stopped"):
		await _consumer_template(engine, tmp_path).instantiate(models=AgentModels(default=mock_llm))
	assert record == ["agent"]
	assert not engine._pending_scopes and not engine._pending_plugin_closes
	await engine._kernel.unmount("record")
	assert record == ["agent", "stop", "provider"]
	await engine.close()


def test_runtime_classes_never_choose_a_default_bundle(mock_llm):
	with pytest.raises(TypeError, match="kernel"):
		Host()
	with pytest.raises(ValueError, match="explicitly assembled resource scope"):
		Agent(
			[ReActPlugin()],
			definition=AgentDefinition("raw", "", "", RuntimeConfig()),
			models=AgentModels(default=mock_llm),
		)


async def test_standalone_bundle_owns_and_closes_its_runtime(mock_llm):
	agent = create_agent(
		[ReActPlugin()],
		definition=AgentDefinition("owned", "", "", RuntimeConfig()),
		models=AgentModels(default=mock_llm),
	)
	owner = agent._scope._parent
	assert owner.require(AGENT_FACTORY)
	await agent.close()
	with pytest.raises(RuntimeError, match="closed"):
		owner.require(AGENT_FACTORY)


async def test_standalone_bundle_does_not_overwrite_explicit_scope_ownership(mock_llm):
	kernel = create_runtime_kernel()
	resources = AgentResources(scope=kernel.scope.child())
	with pytest.raises(ValueError, match="owns its scope"):
		create_agent(
			[ReActPlugin()],
			definition=AgentDefinition("owned", "", "", RuntimeConfig()),
			models=AgentModels(default=mock_llm),
			resources=resources,
		)
	assert kernel.require(AGENT_FACTORY)
	await kernel.close()


@pytest.mark.parametrize("name", ["kernel", "workflow_runtime_factory"])
def test_host_services_rejects_plugin_assembly_options(name):
	with pytest.raises(TypeError, match=name):
		HostServices(**{name: object()})

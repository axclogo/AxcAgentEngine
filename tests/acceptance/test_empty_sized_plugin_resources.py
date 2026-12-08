"""Explicit empty plugin resources remain present. 显式注入的空插件资源仍然存在。"""

from collections import deque

import pytest

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.execution import ExecutionConfig, ExecutionContext, ExecutionServices
from axc_agent_engine.extensions.runtime_services import MODEL_CALLER_FACTORY
from axc_agent_engine.host import AgentModels, EventType, LLMStreamChunk, PluginRegistry, ReActPlugin, create_host
from axc_agent_engine.kernel import Kernel
from axc_agent_engine.plugins.runtime.agent_runtime.plugin_manager import PluginManager
from axc_agent_engine.plugins.runtime.model_runtime.plugin import plugin as model_runtime
from tests.engine.test_public_agent_api import PublicModel
from tests.manifests import behavior_manifest


class SizedSink:
	def __init__(self, drain):
		self.pending = deque()
		self.received = []
		self.drain = drain

	def __len__(self):
		return len(self.pending)

	async def emit(self, event):
		self.pending.append(event)
		self.received.append(event)
		if self.drain:
			self.pending.popleft()


@pytest.mark.parametrize("drain", [False, True])
@pytest.mark.parametrize("kind", ["text", "thinking", "tool"])
async def test_model_service_delivers_first_event_to_empty_sized_sink(drain, kind):
	chunk = {
		"text": LLMStreamChunk(content_delta="answer"),
		"thinking": LLMStreamChunk(thinking_delta="reason"),
		"tool": LLMStreamChunk(
			tool_call_delta={"index": 0, "id": "call", "function": {"name": "read", "arguments": "{}"}}
		),
	}[kind]

	class Model(PublicModel):
		async def stream(self, messages, tools=None, **kwargs):
			yield chunk

	kernel = Kernel()
	kernel.mount_sync([model_runtime])
	sink = SizedSink(drain)
	assert not sink
	try:
		caller = kernel.require(MODEL_CALLER_FACTORY)(Model(), None, PluginManager([]))
		context = ExecutionContext(
			config=ExecutionConfig(stream=True), services=ExecutionServices(capabilities=kernel.scope)
		)
		message, buffered = await caller.call(context, [{"role": "user", "content": "go"}], None, sink)
		expected = {
			"text": [EventType.STREAM_START, EventType.STREAM_DELTA],
			"thinking": [EventType.THINKING_START, EventType.THINKING_DELTA, EventType.THINKING_END],
			"tool": [EventType.TOOL_ARGS_PREVIEW],
		}[kind]
		assert [event.type for event in sink.received] == expected
		assert not [event for event in buffered if event.type in expected]
		assert (
			message["tool_calls"][0]["function"]["arguments"] == "{}"
			if kind == "tool"
			else message["content"] == ("answer" if kind == "text" else "")
		)
	finally:
		await kernel.close()


class SizedStateFactory:
	def __init__(self):
		self.created = []

	def __len__(self):
		return len(self.created)

	def __call__(self):
		state = []
		self.created.append(state)
		return state


class StatefulPlugin(BasePlugin):
	category = "capability"
	manifest = behavior_manifest("sized_state")
	config_schema = config_schema([])
	required_resources = ("state_factory",)

	def initialize(self, config, context):
		self.factory = context.resources.require("state_factory")

	async def on_execution_start(self, context):
		state = context.get_plugin_state(self.name, self.factory)
		assert state is context.get_plugin_state(self.name, self.factory)
		state.append("started")


async def test_empty_sized_plugin_state_factory_runs_once_per_run(tmp_path):
	factory = SizedStateFactory()
	assert not factory
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, StatefulPlugin])
	host = create_host(plugin_registry=registry, resources={"state_factory": factory})
	path = tmp_path / "worker.yaml"
	path.write_text("name: worker\nplugins: {react: {enabled: true}, sized_state: {enabled: true}}")
	try:
		agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=PublicModel()))
		assert await agent.run("first") == "answer"
		assert await agent.run("second") == "answer"
		assert factory.created == [["started"], ["started"]]
		assert factory.created[0] is not factory.created[1]
	finally:
		await host.close()

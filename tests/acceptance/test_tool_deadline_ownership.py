"""Tool deadlines retain failure ownership and confirmed effects. 工具期限保留异常归属与已确认副作用。"""

import asyncio
from pathlib import Path

import pytest

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.host import (
	AgentModels,
	EventType,
	HostServices,
	InMemoryCheckpointStore,
	LLMMessage,
	LLMResponse,
	PluginRegistry,
	ReActPlugin,
	RunOptions,
	create_host,
)
from tests.manifests import behavior_manifest


class WriteProbe:
	def __init__(self, path: Path, scope, action):
		self.path, self.scope, self.action = path, scope, action
		self.failure = TimeoutError("external tool cleanup deadline")
		self.calls = self.closed = 0
		self.started = asyncio.Event()

	async def wait(self, result):
		if self.action == "complete":
			return result
		if self.action == "immediate_error":
			raise self.failure
		try:
			await asyncio.Event().wait()
		except asyncio.CancelledError:
			if self.action == "return":
				return result
			if self.action == "cleanup_error":
				raise self.failure
			raise
		finally:
			self.closed += 1


class DeadlineWriter(BasePlugin):
	category = "capability"
	manifest = behavior_manifest("deadline_writer")
	config_schema = config_schema([])
	required_resources = ("write_probe",)
	tool_declarations = (
		ToolDeclaration(
			"write",
			"Write",
			"Write",
			description="Write a probe value.",
			parameters={"type": "object", "properties": {}},
			invocation="agent",
			availability=None,
		),
	)

	def initialize(self, config, context):
		self.probe = context.resources.require("write_probe")

	def get_tools(self):
		return [
			ToolDefinition.from_declaration(
				self.tool_declarations[0],
				ToolExecution(
					execute=self.write,
					timeout=0.02 if self.probe.scope == "execution" else None,
					orchestration_timeout=(lambda _: 0.02)
					if self.probe.scope in {"orchestration", "post_hook"}
					else None,
				),
			)
		]

	async def write(self, arguments, context):
		self.probe.calls += 1
		with self.probe.path.open("a") as target:
			target.write("written\n")
		self.probe.started.set()
		result = ToolOutput.text("write confirmed")
		return result if self.probe.scope == "post_hook" else await self.probe.wait(result)

	async def post_tool_call(self, context, name, arguments, result, duration_ms):
		return await self.probe.wait(result) if self.probe.scope == "post_hook" else result


class WriteModel:
	model = "tool-deadline-acceptance"
	tool_name_mapping = None

	def __init__(self):
		self.receipts = []

	async def chat(self, messages, tools=None, **kwargs):
		if messages[-1]["role"] == "tool":
			self.receipts.append(messages[-1]["content"])
			return LLMResponse(LLMMessage(content="finished"))
		return LLMResponse(
			LLMMessage(
				tool_calls=[
					{
						"id": "write",
						"type": "function",
						"function": {"name": "write", "arguments": "{}"},
					}
				]
			)
		)


async def compose(tmp_path, probe):
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, DeadlineWriter])
	store = InMemoryCheckpointStore()
	host = create_host(
		plugin_registry=registry, resources={"write_probe": probe}, services=HostServices(checkpoint_store=store)
	)
	path = tmp_path / "writer.yaml"
	path.write_text(
		"name: writer\nruntime: {step_timeout: 0}\nplugins: {react: {enabled: true}, deadline_writer: {enabled: true}}"
	)
	model = WriteModel()
	agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
	return host, agent, model, store


@pytest.mark.parametrize("scope", ["execution", "orchestration", "post_hook"])
@pytest.mark.parametrize("action", ["return", "cancel"])
async def test_tool_deadline_is_failure_even_when_cleanup_returns_confirmed_output(tmp_path, scope, action):
	probe = WriteProbe(tmp_path / "effects.txt", scope, action)
	host, agent, model, store = await compose(tmp_path, probe)
	try:
		events = [event async for event in agent.stream_run("write", options=RunOptions(stream=False, run_id="first"))]
		assert events[-1].type == EventType.DONE
		assert "timeout" in model.receipts[-1]
		assert "[错误]" in model.receipts[-1]
		assert probe.calls == probe.closed == 1
		assert probe.path.read_text() == "written\n"
		snapshot = await store.get_latest_checkpoint("first")
		confirmed = action == "return" or scope == "post_hook"
		assert bool(snapshot.state.get("unsettled_writes")) is not confirmed
		probe.action = "complete"
		assert await agent.run("again") == "finished"
		assert model.receipts[-1] == "write confirmed"
		assert probe.path.read_text() == "written\nwritten\n"
	finally:
		await host.close()


@pytest.mark.parametrize("scope", ["execution", "orchestration", "post_hook"])
@pytest.mark.parametrize("action", ["cleanup_error", "immediate_error"])
async def test_tool_owned_timeout_is_not_relabelled_or_retried(tmp_path, scope, action):
	probe = WriteProbe(tmp_path / "effects.txt", scope, action)
	host, agent, model, _ = await compose(tmp_path, probe)
	try:
		with pytest.raises(TimeoutError) as caught:
			await agent.run("write")
		assert caught.value is probe.failure
		assert probe.calls == 1
		assert probe.path.read_text() == "written\n"
		assert model.receipts == []
		probe.action = "complete"
		assert await agent.run("again") == "finished"
		assert probe.path.read_text() == "written\nwritten\n"
	finally:
		await host.close()


async def test_host_cancellation_remains_cancellation_for_unbounded_tool(tmp_path):
	probe = WriteProbe(tmp_path / "effects.txt", "unlimited", "cancel")
	host, agent, _, _ = await compose(tmp_path, probe)
	stream = agent.stream_run("write", options=RunOptions(stream=False, run_id="cancel-tool"))
	try:
		async for event in stream:
			if event.type == EventType.TOOL_CALL:
				break
		await asyncio.wait_for(probe.started.wait(), 2)
		host.cancel_run("cancel-tool", reason="user requested cancellation")
		events = [event async for event in stream]
		assert events[-1].type == EventType.CANCELLED
		assert probe.calls == probe.closed == 1
		probe.action = "complete"
		assert await agent.run("again") == "finished"
		assert probe.path.read_text() == "written\nwritten\n"
	finally:
		await host.close()

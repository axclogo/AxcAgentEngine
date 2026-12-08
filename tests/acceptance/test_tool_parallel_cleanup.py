"""Parallel read cleanup retains every provider failure. 并行读取清理保留每个供应方异常。"""

import asyncio
from functools import partial

import pytest

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.schema import ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.host import (
	AgentModels,
	EventType,
	LLMMessage,
	LLMResponse,
	PluginRegistry,
	ReActPlugin,
	RunOptions,
	create_host,
)
from tests.manifests import behavior_manifest


class ReadProbe:
	def __init__(self, path):
		self.path = path
		self.started = self.finished = 0
		self.ready = asyncio.Event()
		self.errors = [RuntimeError(f"read cleanup {index}") for index in range(2)]
		self.finish = False

	async def read(self, index, arguments, context):
		text = self.path.read_text()
		if self.finish:
			return ToolOutput.text(text)
		self.started += 1
		if self.started == 2:
			self.ready.set()
		try:
			await asyncio.Event().wait()
		finally:
			self.finished += 1
			raise self.errors[index]


class ParallelReader(BasePlugin):
	category = "capability"
	manifest = behavior_manifest("parallel_reader")
	config_schema = config_schema([])
	required_resources = ("read_probe",)

	def initialize(self, config, context):
		self.probe = context.resources.require("read_probe")
		self._declared_tools = tuple(
			ToolDeclaration(
				f"read{index}",
				f"Read {index}",
				f"Read {index}",
				description="Read a probe value.",
				parameters={"type": "object", "properties": {}},
				invocation="agent",
				availability=None,
			)
			for index in range(2)
		)

	def get_tools(self):
		return [
			self._tool_definition(
				f"read{index}",
				ToolExecution(execute=partial(self.probe.read, index), is_read_only=True, timeout=None),
			)
			for index in range(2)
		]


class ParallelReadModel:
	model = "parallel-read-cleanup"
	tool_name_mapping = None

	async def chat(self, messages, tools=None, **kwargs):
		if messages[-1]["role"] == "tool":
			return LLMResponse(LLMMessage(content="finished"))
		return LLMResponse(
			LLMMessage(
				tool_calls=[
					{
						"id": f"read{index}",
						"type": "function",
						"function": {"name": f"read{index}", "arguments": "{}"},
					}
					for index in range(2)
				]
			)
		)


async def test_consumer_close_retains_all_parallel_tool_cleanup_failures(tmp_path):
	path = tmp_path / "source.txt"
	path.write_text("actual source")
	probe = ReadProbe(path)
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, ParallelReader])
	host = create_host(plugin_registry=registry, resources={"read_probe": probe})
	yaml = tmp_path / "reader.yaml"
	yaml.write_text(
		"name: reader\nruntime: {step_timeout: 0}\nplugins: {react: {enabled: true}, parallel_reader: {enabled: true}}"
	)
	try:
		agent = await host.load_agent_template(yaml).instantiate(models=AgentModels(default=ParallelReadModel()))
		stream = agent.stream_run("read", options=RunOptions(stream=False))
		async for event in stream:
			if event.type == EventType.TOOL_CALL:
				break
		await asyncio.wait_for(probe.ready.wait(), 2)
		with pytest.raises(ExceptionGroup) as caught:
			await stream.aclose()
		assert set(caught.value.exceptions) == set(probe.errors)
		assert probe.finished == 2
		assert path.read_text() == "actual source"
		probe.finish = True
		assert await agent.run("read again") == "finished"
	finally:
		await host.close()

"""Model argument repair before actual writes. 模型参数纠正后才允许实际写入。"""

import json
from dataclasses import replace

import pytest

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.schema import ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.host import (
	AgentModels,
	LLMMessage,
	LLMResponse,
	LLMStreamChunk,
	PluginRegistry,
	ReActPlugin,
	RunOptions,
	create_host,
)
from tests.manifests import behavior_manifest


class AmountWriter(BasePlugin):
	category = "capability"
	manifest = behavior_manifest("amount_writer")
	config_schema = config_schema([])
	required_resources = ("output", "parameter_type")

	def initialize(self, config, plugin_ctx):
		self.path = plugin_ctx.resources.require("output")
		self.parameter_type = plugin_ctx.resources.require("parameter_type")
		amount_schema = self.parameter_type if isinstance(self.parameter_type, bool) else {"type": self.parameter_type}
		self._declared_tools = (
			ToolDeclaration(
				"write_amount",
				"Write amount",
				"Write amount",
				description="Write one numeric amount.",
				parameters={
					"type": "object",
					"properties": {"amount": amount_schema},
					"required": ["amount"],
				},
				invocation="agent",
				availability=None,
			),
		)

	def get_tools(self):
		return [self._tool_definition("write_amount", ToolExecution(execute=self.write))]

	async def write(self, arguments, context):
		with self.path.open("a") as output:
			output.write(json.dumps(arguments["amount"]) + "\n")
		return ToolOutput.text("written")


class RepairingModel:
	model = "argument-type-acceptance"
	tool_name_mapping = None

	def __init__(self, initial, path, *, corrected=3, error="type mismatch"):
		self.initial, self.path = initial, path
		self.corrected, self.error = corrected, error
		self.calls = 0

	async def chat(self, messages, tools=None, **kwargs):
		self.calls += 1
		if self.calls == 2:
			assert self.error in messages[-1]["content"]
			assert not self.path.exists()
		if self.calls <= 2:
			value = self.initial if self.calls == 1 else self.corrected
			return LLMResponse(
				LLMMessage(
					tool_calls=[
						{
							"id": f"call-{self.calls}",
							"type": "function",
							"function": {"name": "write_amount", "arguments": json.dumps({"amount": value})},
						}
					]
				)
			)
		return LLMResponse(LLMMessage(content="done"))

	async def stream(self, messages, tools=None, **kwargs):
		response = await self.chat(messages, tools, **kwargs)
		if response.message.tool_calls:
			yield LLMStreamChunk(
				tool_call_delta={"tool_calls": response.message.tool_calls}, finish_reason="tool_calls"
			)
		else:
			yield LLMStreamChunk(content_delta=response.message.content, finish_reason="stop")


def create_writer(tmp_path, parameter_type, plugin_type=AmountWriter):
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, plugin_type])
	path = tmp_path / "agent.yaml"
	path.write_text("name: writer\nplugins: {react: {enabled: true}, amount_writer: {enabled: true}}")
	host = create_host(
		plugin_registry=registry, resources={"output": tmp_path / "amounts.txt", "parameter_type": parameter_type}
	)
	return host, host.load_agent_template(path)


@pytest.mark.parametrize("initial", [None, True, False])
@pytest.mark.parametrize("stream", [False, True])
async def test_invalid_numeric_arguments_do_not_write_and_can_be_repaired(tmp_path, initial, stream):
	host, template = create_writer(tmp_path, "number")
	path = tmp_path / "amounts.txt"
	model = RepairingModel(initial, path)
	try:
		agent = await template.instantiate(models=AgentModels(default=model))
		assert await agent.run("write an amount", options=RunOptions(stream=stream)) == "done"
		assert path.read_text() == "3\n"
		assert model.calls == 3
	finally:
		await host.close()


@pytest.mark.parametrize("parameter_type", [["number", "null"], "null"])
async def test_explicit_nullable_schema_permits_null_write(tmp_path, parameter_type):
	class NullableModel:
		model = "nullable-acceptance"
		tool_name_mapping = None

		async def chat(self, messages, tools=None, **kwargs):
			if messages[-1]["role"] == "tool":
				assert messages[-1]["content"] == "written"
				return LLMResponse(LLMMessage(content="done"))
			return LLMResponse(
				LLMMessage(
					tool_calls=[
						{
							"id": "nullable",
							"type": "function",
							"function": {"name": "write_amount", "arguments": '{"amount": null}'},
						}
					]
				)
			)

	host, template = create_writer(tmp_path, parameter_type)
	try:
		agent = await template.instantiate(models=AgentModels(default=NullableModel()))
		assert await agent.run("write a nullable amount") == "done"
		assert (tmp_path / "amounts.txt").read_text() == "null\n"
	finally:
		await host.close()


@pytest.mark.parametrize("parameter_type", ["custom_type", ["number", "custom_type"], ["null", "unknown"], []])
async def test_invalid_declared_type_fails_before_any_write(tmp_path, parameter_type):
	from axc_agent_engine.host import PluginInitError

	host, template = create_writer(tmp_path, parameter_type)
	path = tmp_path / "amounts.txt"
	model = RepairingModel(None if parameter_type == ["null", "unknown"] else 3, path)
	try:
		with pytest.raises(PluginInitError, match="参数 JSON Schema 非法"):
			await template.instantiate(models=AgentModels(default=model))
		assert model.calls == 0
		assert not path.exists()
	finally:
		await host.close()


class OptionalUnitWriter(AmountWriter):
	def initialize(self, config, plugin_ctx):
		super().initialize(config, plugin_ctx)
		self._declared_tools = tuple(
			replace(
				item,
				parameters={
					**item.parameters,
					"properties": {"amount": {"type": "number"}, "unit": {"type": self.parameter_type}},
				},
			)
			for item in self._declared_tools
		)


@pytest.mark.parametrize("invalid_type", ["str", ["string", "unknown"], []])
async def test_invalid_optional_type_rejected_before_model_and_corrected_registration_can_run(tmp_path, invalid_type):
	from axc_agent_engine.host import PluginInitError

	host, template = create_writer(tmp_path, invalid_type, OptionalUnitWriter)
	path = tmp_path / "amounts.txt"
	model = RepairingModel(True, path)
	try:
		with pytest.raises(PluginInitError, match="参数 JSON Schema 非法"):
			await template.instantiate(models=AgentModels(default=model))
		assert model.calls == 0
		assert host.find_agent("writer") is None
		assert not path.exists()
		agent = await template.instantiate(models=AgentModels(default=model), mounts={"parameter_type": "string"})
		assert await agent.run("write without an optional unit") == "done"
		assert path.read_text() == "3\n"
	finally:
		await host.close()


class EnumWriter(AmountWriter):
	def initialize(self, config, plugin_ctx):
		self.path = plugin_ctx.resources.require("output")
		self.parameter_type = plugin_ctx.resources.require("parameter_type")
		self._declared_tools = (
			ToolDeclaration(
				"write_amount",
				"Write amount",
				"Write amount",
				description="Write one numeric amount.",
				parameters={
					"type": "object",
					"properties": {"amount": {"enum": self.parameter_type}},
					"required": ["amount"],
				},
				invocation="agent",
				availability=None,
			),
		)


@pytest.mark.parametrize("selection", [([1], True, 1), ([True], 1, True), ([0], False, 0)])
@pytest.mark.parametrize("stream", [False, True])
async def test_enum_only_boolean_number_mismatch_can_be_repaired_before_write(tmp_path, selection, stream):
	choices, initial, corrected = selection
	host, template = create_writer(tmp_path, choices, EnumWriter)
	path = tmp_path / "amounts.txt"
	model = RepairingModel(initial, path, corrected=corrected, error="must be one of")
	try:
		agent = await template.instantiate(models=AgentModels(default=model))
		assert await agent.run("write a choice", options=RunOptions(stream=stream)) == "done"
		assert path.read_text() == json.dumps(corrected) + "\n"
		assert model.calls == 3
	finally:
		await host.close()


@pytest.mark.parametrize("schema_type", ["integer", ["integer", "null"]])
@pytest.mark.parametrize("amount", [1.0, -2.0])
async def test_integer_schema_accepts_json_integral_numbers_without_coercion(tmp_path, schema_type, amount):
	class IntegralModel:
		model = "integral-json-number"
		tool_name_mapping = None

		async def chat(self, messages, tools=None, **kwargs):
			if messages[-1]["role"] == "tool":
				assert messages[-1]["content"] == "written"
				return LLMResponse(LLMMessage(content="done"))
			return LLMResponse(
				LLMMessage(
					tool_calls=[
						{
							"id": "integral",
							"type": "function",
							"function": {
								"name": "write_amount",
								"arguments": json.dumps({"amount": amount}),
							},
						}
					]
				)
			)

	host, template = create_writer(tmp_path, schema_type)
	try:
		agent = await template.instantiate(models=AgentModels(default=IntegralModel()))
		assert await agent.run("write an integral amount") == "done"
		assert (tmp_path / "amounts.txt").read_text() == json.dumps(amount) + "\n"
	finally:
		await host.close()

"""Exercise declared callbacks and boolean schemas through a host. 经宿主验证执行回调及布尔声明。"""

import json
from dataclasses import replace

import pytest

from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.host import AgentModels, LLMMessage, LLMResponse, RunOptions
from axc_agent_engine.plugins.runtime.tool_runtime.tools.executor import SingleToolExecutor
from tests.acceptance.test_tool_argument_types import AmountWriter, RepairingModel, create_writer
from tests.tooling import declared_tool


class SizedWrite:
	def __init__(self, path):
		self.path, self.calls = path, []

	def __len__(self):
		return len(self.calls)

	async def __call__(self, arguments, context):
		self.calls.append(arguments)
		with self.path.open("a") as output:
			output.write(json.dumps(arguments["amount"]) + "\n")
		return ToolOutput.text("written")


class SizedWriterPlugin(AmountWriter):
	def get_tools(self):
		tools = super().get_tools()
		tools[0].execute = SizedWrite(self.path)
		return tools


class BooleanWriterPlugin(AmountWriter):
	def initialize(self, config, plugin_ctx):
		super().initialize(config, plugin_ctx)
		self._declared_tools = tuple(
			replace(item, parameters={"type": "object", "properties": {"amount": self.parameter_type}})
			for item in self._declared_tools
		)

	async def write(self, arguments, context):
		if "amount" not in arguments:
			return ToolOutput.text("omitted")
		return await super().write(arguments, context)


class ObjectKeywordPlugin(AmountWriter):
	def initialize(self, config, plugin_ctx):
		self.path = plugin_ctx.resources.require("output")
		self.parameter_type = plugin_ctx.resources.require("parameter_type")
		parameters = {"properties": {"amount": {"type": "number"}}, "required": ["amount"]}
		if self.parameter_type != "omitted":
			parameters["type"] = self.parameter_type
		self._declared_tools = (
			ToolDeclaration(
				"write_amount",
				"Write amount",
				"Write amount",
				description="Write one numeric amount.",
				parameters=parameters,
				invocation="agent",
				availability=None,
			),
		)


class WriteModel:
	model = "callback-contract"
	tool_name_mapping = None

	def __init__(self, path, value, *, reject=False):
		self.path, self.value, self.reject = path, value, reject
		self.rejections = 0

	async def chat(self, messages, tools=None, **kwargs):
		arguments = {"amount": self.value}
		if messages[-1]["role"] == "tool":
			receipt = messages[-1]["content"]
			if receipt in {"written", "omitted"}:
				return LLMResponse(LLMMessage(content="done"))
			assert self.reject and "Parameter 'amount' is not allowed" in receipt
			assert not self.path.exists()
			self.rejections += 1
			arguments = {}
		return LLMResponse(
			LLMMessage(
				tool_calls=[
					{
						"id": "write",
						"type": "function",
						"function": {
							"name": "write_amount",
							"arguments": json.dumps(arguments),
						},
					}
				]
			)
		)


async def test_empty_sized_executor_runs_first_and_subsequent_calls(tmp_path):
	host, template = create_writer(tmp_path, "number", SizedWriterPlugin)
	path = tmp_path / "amounts.txt"
	try:
		agent = await template.instantiate(models=AgentModels(default=WriteModel(path, 3)))
		for expected in ["3\n", "3\n3\n"]:
			assert await agent.run("write", options=RunOptions(stream=False)) == "done"
			assert path.read_text() == expected
	finally:
		await host.close()


@pytest.mark.parametrize("value", [None, True, 3, "value", [1], {"nested": 1}])
async def test_true_property_schema_accepts_any_json_value(tmp_path, value):
	host, template = create_writer(tmp_path, True, BooleanWriterPlugin)
	path = tmp_path / "amounts.txt"
	try:
		agent = await template.instantiate(models=AgentModels(default=WriteModel(path, value)))
		assert await agent.run("write", options=RunOptions(stream=False)) == "done"
		assert path.read_text() == json.dumps(value) + "\n"
	finally:
		await host.close()


@pytest.mark.parametrize("value", [None, True, 3, "value", [1], {"nested": 1}])
async def test_false_property_schema_rejects_without_write_and_model_can_omit_it(tmp_path, value):
	host, template = create_writer(tmp_path, False, BooleanWriterPlugin)
	path = tmp_path / "amounts.txt"
	model = WriteModel(path, value, reject=True)
	try:
		agent = await template.instantiate(models=AgentModels(default=model))
		assert await agent.run("omit forbidden parameter", options=RunOptions(stream=False)) == "done"
		assert model.rejections == 1
		assert not path.exists()
	finally:
		await host.close()


@pytest.mark.parametrize("root_type", ["omitted", ["object", "null"]])
@pytest.mark.parametrize("missing", [False, True])
async def test_object_keywords_apply_without_exact_object_type(tmp_path, root_type, missing):
	class ArgumentModel(RepairingModel):
		async def chat(self, messages, tools=None, **kwargs):
			response = await super().chat(messages, tools, **kwargs)
			if missing and self.calls == 1:
				response.message.tool_calls[0]["function"]["arguments"] = "{}"
			return response

	host, template = create_writer(tmp_path, root_type, ObjectKeywordPlugin)
	path = tmp_path / "amounts.txt"
	model = ArgumentModel(True, path, error="Missing required parameter" if missing else "type mismatch")
	try:
		agent = await template.instantiate(models=AgentModels(default=model))
		assert await agent.run("write valid amount") == "done"
		assert model.calls == 3
		assert path.read_text() == "3\n"
	finally:
		await host.close()


async def test_empty_sized_before_execute_callback_is_called_in_order():
	events = []

	class Prepare:
		def __len__(self):
			return len(events)

		async def __call__(self):
			events.append("prepare")

	async def execute(arguments, context):
		events.append("execute")
		return ToolOutput.text("done")

	tool = declared_tool(name="ordered", display_name="Ordered", execute=execute)
	assert (await SingleToolExecutor().execute(tool, {}, before_execute=Prepare())).success
	assert events == ["prepare", "execute"]

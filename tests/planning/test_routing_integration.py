"""End-to-end routing tests through Engine, Agent, ReAct, and POR."""

import json
from typing import ClassVar

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.events import EventType
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.schema import LLMStreamChunk, LLMUsage, ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
from tests.host import host_engine
from tests.manifests import behavior_manifest

PLAN_CONTENT = json.dumps(
	{
		"goal": "complete routed task",
		"steps": [
			{
				"step_id": 1,
				"description": "execute the routed step",
				"depends_on": [],
				"tools_needed": [],
			}
		],
	}
)


class RoutingProvider:
	model = "routing-sequence"
	tool_name_mapping = None

	def __init__(self, responses: list[dict]) -> None:
		self.responses = list(responses)
		self.requests: list[list[dict]] = []

	async def chat(self, messages, tools=None, **kwargs):
		from tests.models import TextProvider

		return await TextProvider(self.ask).chat(messages, **kwargs)

	async def stream(self, messages, tools=None, **kwargs):
		self.requests.append([dict(message) for message in messages])
		response = self.responses.pop(0)
		yield LLMStreamChunk(
			content_delta=response.get("content", ""),
			tool_call_delta=response.get("tool_call"),
			usage=LLMUsage(input_tokens=1, output_tokens=1),
		)

	async def ask(self, prompt, **kwargs):
		if prompt.startswith("Extract facts worth retaining"):
			return "[]"
		return json.dumps({"action": "done", "step_ok": True, "goal_achieved": True})

	async def close(self):
		pass


class RoutingToolPlugin(BasePlugin):
	category = "capability"
	manifest = behavior_manifest("routing_tool")
	config_schema = config_schema([])
	invocations: ClassVar[list[dict]] = []
	tool_declarations = (
		ToolDeclaration(
			"routing_echo",
			"测试工具",
			"Routing echo",
			description="Echo a routed value.",
			parameters={
				"type": "object",
				"properties": {"value": {"type": "string"}},
				"required": ["value"],
			},
			invocation="agent",
			availability=None,
		),
	)

	def get_tools(self):
		async def echo(arguments, context):
			type(self).invocations.append(dict(arguments))
			return ToolOutput.text(f"echo:{arguments['value']}")

		return [ToolDefinition.from_declaration(self.tool_declarations[0], ToolExecution(execute=echo))]


async def _agent(tmp_path, provider, routing_mode: str, with_tool: bool = False):
	import yaml

	from axc_agent_engine.plugins.general.reasoning.por.plugin import PORPlugin
	from axc_agent_engine.plugins.general.reasoning.react.plugin import ReActPlugin

	strategy = ReActPlugin if routing_mode == "react_only" else PORPlugin
	registry = PluginRegistry()
	registry.register_plugin(strategy)
	plugins = {strategy.name: {"enabled": True}}
	if strategy is PORPlugin:
		plugins["por"]["mode"] = routing_mode
	if with_tool:
		RoutingToolPlugin.invocations = []
		registry.register_plugin(RoutingToolPlugin)
		plugins["routing_tool"] = {"enabled": True}
	path = tmp_path / f"routing_{routing_mode}.yaml"
	path.write_text(
		yaml.safe_dump(
			{
				"name": f"routing_{routing_mode}",
				"system_prompt": "Route deterministically.",
				"runtime": {"max_rounds": 8},
				"plugins": plugins,
			}
		)
	)
	engine = host_engine(plugin_registry=registry)
	agent = await engine.load_agent_template(str(path)).instantiate(models=AgentModels(default=provider))
	return engine, agent


async def test_auto_mode_hands_structured_plan_to_real_por_runtime(tmp_path):
	provider = RoutingProvider(
		[
			{"content": PLAN_CONTENT},
			{"content": "routed step result"},
			{"content": "routed final summary"},
		]
	)
	engine, agent = await _agent(tmp_path, provider, "auto")
	try:
		events = [event async for event in agent.stream_run("route this task", session_id="por-auto")]
	finally:
		await engine.close()

	types = [event.type for event in events]
	assert types.index(EventType.PLAN_CREATED) < types.index(EventType.STEP_START)
	assert types.index(EventType.STEP_START) < types.index(EventType.STEP_COMPLETED) < types.index(EventType.DONE)
	assert events[-1].content == "routed final summary"
	assert len(provider.requests) == 3
	assert any("当前步骤 1" in str(message.get("content", "")) for message in provider.requests[1])


async def test_react_only_treats_structured_plan_as_final_answer(tmp_path):
	provider = RoutingProvider([{"content": PLAN_CONTENT}])
	engine, agent = await _agent(tmp_path, provider, "react_only")
	try:
		events = [event async for event in agent.stream_run("do not enter por")]
	finally:
		await engine.close()

	assert not any(
		event.type in {EventType.PLAN_CREATED, EventType.STEP_START, EventType.STEP_COMPLETED} for event in events
	)
	assert events[-1].type == EventType.DONE
	assert events[-1].content == PLAN_CONTENT
	assert len(provider.requests) == 1


async def test_tool_call_takes_precedence_over_plan_like_content(tmp_path):
	provider = RoutingProvider(
		[
			{
				"content": PLAN_CONTENT,
				"tool_call": {
					"index": 0,
					"id": "mixed-tool-call",
					"function": {"name": "routing_echo", "arguments": '{"value":"mixed"}'},
				},
			},
			{"content": "react continued after tool"},
		]
	)
	engine, agent = await _agent(tmp_path, provider, "auto", with_tool=True)
	try:
		events = [event async for event in agent.stream_run("use the requested tool")]
	finally:
		await engine.close()

	assert RoutingToolPlugin.invocations == [{"value": "mixed"}]
	assert any(event.type == EventType.TOOL_CALL for event in events)
	assert any(event.type == EventType.TOOL_RESULT and event.content == "echo:mixed" for event in events)
	assert not any(event.type == EventType.PLAN_CREATED for event in events)
	assert events[-1].type == EventType.DONE
	assert events[-1].content == "react continued after tool"
	assert provider.requests[1][-1]["role"] == "tool"

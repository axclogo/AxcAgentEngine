"""Engine task lifecycle and delegation integration. 引擎任务生命周期与委派集成测试。"""

import asyncio
import os
from copy import deepcopy
from unittest.mock import AsyncMock

import pytest

from axc_agent_engine.adapters.storage.in_memory import InMemoryMessageBus
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.host import HostServices
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.schema import (
	LLMMessage,
	LLMResponse,
	LLMStreamChunk,
	LLMUsage,
	ToolDefinition,
	ToolExecution,
)
from axc_agent_engine.extensions.tool_names import ToolNameMappingConfig
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.general.coordination.collaboration.plugin import CollaborationPlugin
from axc_agent_engine.plugins.general.reasoning.react.plugin import ReActPlugin
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
from axc_agent_engine.plugins.runtime.task_runtime.plugin import task_runtime_plugin
from tests.host import host_engine
from tests.manifests import behavior_manifest
from tests.task_fixtures import candidate_response


def _make_mock_llm():
	from axc_agent_engine.extensions.schema import LLMMessage, LLMResponse, LLMUsage

	class MockLLMProvider:
		model = "test"
		tool_name_mapping = ToolNameMappingConfig()

		def __init__(self):
			self.chat = AsyncMock(
				return_value=LLMResponse(
					message=LLMMessage(content="ok"),
					usage=LLMUsage(input_tokens=1, output_tokens=1),
				)
			)
			self.ask = AsyncMock(return_value="ok")
			self.close = AsyncMock()

		async def stream(self, messages, tools=None, **kwargs):
			if False:
				yield None

	return MockLLMProvider()


def _write_agent_yaml(tmp_dir, name="test_agent"):
	yaml_content = f"""
name: {name}
description: test
system_prompt: "you are a test agent"
runtime:
  max_rounds: 5
plugins:
  react:
    enabled: true
"""
	path = os.path.join(tmp_dir, f"{name}.yaml")
	with open(path, "w") as f:
		f.write(yaml_content)
	return path


class SequenceLLMProvider:
	model = "test"
	tool_name_mapping = ToolNameMappingConfig()

	def __init__(self, responses: list[LLMResponse]) -> None:
		self.responses = responses
		self.index = 0
		self.calls: list[list[dict]] = []
		self.ask = AsyncMock(return_value="ok")
		self.close = AsyncMock()

	async def chat(self, messages, tools=None, **kwargs):
		self.calls.append(deepcopy(messages))
		index = min(self.index, len(self.responses) - 1)
		self.index += 1
		return self.responses[index]

	async def stream(self, messages, tools=None, **kwargs):
		response = await self.chat(messages, tools, **kwargs)
		message = response.message
		if message.tool_calls:
			for index, tool_call in enumerate(message.tool_calls):
				yield LLMStreamChunk(tool_call_delta={**tool_call, "index": index})
			return
		if message.content:
			yield LLMStreamChunk(content_delta=message.content, usage=response.usage)


def _response(content: str = "", tool_calls: list[dict] | None = None) -> LLMResponse:
	return LLMResponse(
		message=LLMMessage(content=content, tool_calls=tool_calls or []),
		usage=LLMUsage(input_tokens=1, output_tokens=1),
	)


class ChildToolPlugin(BasePlugin):
	category = "capability"
	manifest = behavior_manifest("child_tools")
	config_schema = config_schema([])
	tool_declarations = (
		ToolDeclaration(
			"child_tool",
			"测试工具",
			"Child tool",
			description="Return child tool evidence.",
			parameters={"type": "object", "properties": {}},
			invocation="agent",
			availability=None,
		),
	)

	def get_tools(self):
		async def child_tool(args, ctx):
			return ToolOutput.text("child tool result")

		return [ToolDefinition.from_declaration(self.tool_declarations[0], ToolExecution(execute=child_tool))]


async def test_real_engine_nested_tools_work_with_one_execution_slot(tmp_path):
	import json
	from dataclasses import replace

	from axc_agent_engine.adapters.storage.memory_tasks import InMemoryTaskStore
	from axc_agent_engine.extensions.host import ConcurrencyConfig
	from axc_agent_engine.plugins.runtime.task_runtime.models import RequirementRevision, TaskStatus
	from tests.plugins.test_collaboration_plugin import proposal
	from tests.task_fixtures import contract
	from tests.tasks.test_runtime import resources, response

	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, CollaborationPlugin])
	engine = host_engine(
		runtime_plugins=(task_runtime_plugin(replace(resources(InMemoryTaskStore()), max_concurrent=1)),),
		plugin_registry=registry,
		concurrency=ConcurrencyConfig(max_concurrent_runs=1),
	)
	parent_path = tmp_path / "parent.yaml"
	parent_path.write_text("""name: parent
system_prompt: parent
runtime:
  max_rounds: 5
  allowed_capabilities: [agent_call]
plugins:
  react:
    enabled: true
  collaboration:
    enabled: true
""")
	parent_model = SequenceLLMProvider(
		[
			_response(
				tool_calls=[
					{"id": "delegate", "function": {"name": "delegate_task", "arguments": json.dumps(proposal())}}
				]
			),
			_response(
				tool_calls=[{"id": "wait", "function": {"name": "wait_task", "arguments": '{"task_id":"child"}'}}]
			),
			candidate_response(response()),
		]
	)
	child_model = SequenceLLMProvider([candidate_response(response())])
	await engine.load_agent_template(str(parent_path)).instantiate(models=AgentModels(default=parent_model))
	await engine.load_agent_template(_write_agent_yaml(str(tmp_path), "worker")).instantiate(
		models=AgentModels(default=child_model)
	)
	await engine.tasks.requirements.create(
		RequirementRevision(
			scope_id="project",
			requirement_id="R1",
			revision=1,
			source_text="计数必须为正整数。",
		)
	)
	await engine.tasks.submit_task(contract().model_copy(update={"agent_name": "parent"}), "root")
	result = await asyncio.wait_for(engine.tasks.execute_task("task"), timeout=5)
	assert result.status == TaskStatus.ACCEPTED
	child = await engine.tasks.get_task("child")
	assert child.status == TaskStatus.ACCEPTED
	assert child.attempts[-1].manifest.requirements == result.attempts[-1].manifest.requirements
	assert child.attempts[-1].run_id != result.attempts[-1].run_id
	assert "计数必须为正整数。" in child_model.calls[0][-1]["content"]
	observed = json.loads(next(m["content"] for m in parent_model.calls[-1] if m.get("name") == "wait_task"))
	assert observed["status"] == "accepted"
	assert observed["attempts"][-1]["result"]["output"]["count"] == 1
	assert observed["attempts"][-1]["verifications"][0]["passed"] is True
	await engine.close()


async def test_engine_without_task_resources_fails_when_loading_collaboration(tmp_path):
	registry = PluginRegistry()
	registry.register_plugin(CollaborationPlugin)
	engine = host_engine(plugin_registry=registry)
	path = tmp_path / "caller.yaml"
	path.write_text("name: caller\nplugins:\n  collaboration:\n    enabled: true\n")
	with pytest.raises(ValueError, match="collaboration"):
		await engine.load_agent_template(str(path)).instantiate(models=AgentModels(default=_make_mock_llm()))
	await engine.close()


def test_engine_has_no_implicit_bus_consumer():
	engine = host_engine(services=HostServices(message_bus=InMemoryMessageBus()))
	assert not hasattr(engine, "_dispatcher")


async def test_task_por_plan_uses_contracts_and_independent_child_verification(tmp_path):
	import json

	from axc_agent_engine.adapters.storage.memory_tasks import InMemoryTaskStore
	from axc_agent_engine.plugins.general.reasoning.por.plugin import PORPlugin
	from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
	from axc_agent_engine.plugins.runtime.task_runtime.models import RequirementRevision, TaskStatus
	from tests.plugins.test_collaboration_plugin import proposal
	from tests.task_fixtures import contract
	from tests.tasks.test_runtime import resources, response

	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, PORPlugin])
	engine = host_engine(
		runtime_plugins=(task_runtime_plugin(resources(InMemoryTaskStore())),), plugin_registry=registry
	)
	parent_path = tmp_path / "planner.yaml"
	parent_path.write_text("""name: planner
runtime:
  max_rounds: 10
  allowed_capabilities: [agent_call]
plugins:
  por: {enabled: true, mode: por_first}
""")
	model = SequenceLLMProvider([_response(json.dumps({"tasks": [proposal()]})), candidate_response(response())])
	await engine.load_agent_template(str(parent_path)).instantiate(models=AgentModels(default=model))
	await engine.load_agent_template(_write_agent_yaml(str(tmp_path), "worker")).instantiate(
		models=AgentModels(default=SequenceLLMProvider([candidate_response(response())])),
	)
	await engine.tasks.requirements.create(
		RequirementRevision(
			scope_id="project",
			requirement_id="R1",
			revision=1,
			source_text="计数必须为正整数。",
		)
	)
	await engine.tasks.submit_task(contract().model_copy(update={"agent_name": "planner"}), "root")
	result = await asyncio.wait_for(engine.tasks.execute_task("task"), 5)
	assert result.status == TaskStatus.ACCEPTED
	assert (await engine.tasks.get_task("child")).status == TaskStatus.ACCEPTED
	assert any("原始需求 ID" in str(message) for message in model.calls[0])
	assert "worker_id" not in str(model.calls)
	assert "lease_until" not in str(model.calls)
	await engine.close()

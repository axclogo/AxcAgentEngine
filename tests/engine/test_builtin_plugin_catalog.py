from tests.knowledge import EmptyKnowledgeIndex

"""Exercise the official catalog through a host. 通过宿主入口验证官方插件目录。"""

import sys

import pytest
import yaml

from axc_agent_engine.adapters.storage.in_memory import InMemoryKVStore, InMemoryMessageBus, InMemorySpanStore
from axc_agent_engine.bundles.builtin import (
	BUILTIN_PLUGINS,
	OutputFormatPlugin,
	PostProcessPlugin,
	ReActPlugin,
)
from axc_agent_engine.extensions.events import EventType
from axc_agent_engine.extensions.host import HostServices
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.host import LocalPythonProgramExecutor
from axc_agent_engine.plugins.general.context.graph.host import InMemoryGraphStore
from axc_agent_engine.plugins.general.output.output_format.host import OutputContractError
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
from axc_agent_engine.plugins.runtime.task_runtime.plugin import task_runtime_plugin
from tests.engine.test_engine_task_lifecycle import SequenceLLMProvider, _response
from tests.host import host_engine
from tests.models import TextProvider
from tests.planning.test_routing_integration import PLAN_CONTENT
from tests.plugins.sessions_fake import FakeSessionService
from tests.plugins.test_mcp_plugin import SERVER_CODE


@pytest.fixture
async def builtin_host(tmp_path):
	from axc_agent_engine.adapters.storage.memory_tasks import InMemoryTaskStore
	from tests.tasks.test_runtime import resources

	registry = PluginRegistry()
	registry.register_plugins(BUILTIN_PLUGINS.values())
	engine = host_engine(
		runtime_plugins=(task_runtime_plugin(resources(InMemoryTaskStore())),),
		plugin_registry=registry,
		services=HostServices(
			kv_store=InMemoryKVStore(), span_store=InMemorySpanStore(), message_bus=InMemoryMessageBus()
		),
	)
	plugins = {name: {"enabled": True} for name in BUILTIN_PLUGINS}
	plugins["mcp"]["servers"] = [{"name": "local", "command": sys.executable, "args": ["-c", SERVER_CODE]}]
	plugins["builtin_tools"]["load"] = ["get_time"]
	plugins["post_process"]["append_stats"] = True
	path = tmp_path / "catalog.yaml"
	path.write_text(
		yaml.safe_dump({"name": "catalog", "runtime": {"strategy": "react"}, "plugins": plugins}), encoding="utf-8"
	)
	try:
		yield engine.load_agent_template(str(path))
	finally:
		await engine.close()


@pytest.mark.parametrize("strategy", ["react", "por"])
async def test_official_plugins_run_together(builtin_host, strategy):
	echo = {"type": "function", "id": "echo", "function": {"name": "mcp_local_echo", "arguments": '{"text":"ok"}'}}
	responses = [_response(tool_calls=[echo])] if strategy == "react" else [_response(PLAN_CONTENT), _response("step")]
	provider = SequenceLLMProvider([*responses, _response("complete")])
	provider.ask.side_effect = lambda prompt, **kwargs: (
		"[]"
		if prompt.startswith("Extract facts worth retaining")
		else '{"action":"done","step_ok":true,"goal_achieved":true}'
	)
	agent = await builtin_host.instantiate(
		models=AgentModels(default=provider, utility=TextProvider(provider.ask)),
		mounts={
			"graph.store": InMemoryGraphStore(),
			"program.executor": LocalPythonProgramExecutor(),
			"skill.catalog": [{"name": "example", "content": "Run a task"}],
			"knowledge.index": EmptyKnowledgeIndex(),
			"sessions.service": FakeSessionService(),
		},
		overrides={"runtime.strategy": strategy},
	)
	events = [event async for event in agent.stream_run("complete the task")]
	assert events[-1].type == EventType.DONE, events[-1]
	assert events[-1].content.startswith("complete\n\n---\n执行统计:")
	if strategy == "react":
		assert any(event.type == EventType.TOOL_RESULT and event.content == "echo:ok" for event in events)
	else:
		assert any(event.type == EventType.PLAN_CREATED for event in events)


@pytest.mark.parametrize("append_stats", [False, True])
async def test_output_contract_checks_delivered_text(tmp_path, mock_llm, append_stats):
	registry = PluginRegistry()
	registry.register_plugins([OutputFormatPlugin, PostProcessPlugin, ReActPlugin])
	engine = host_engine(plugin_registry=registry)
	plugins = {
		"react": {"enabled": True},
		"output_format": {"enabled": True, "type": "text", "strict": True, "auto_repair": False, "max_output_chars": 5},
		"post_process": {"enabled": True},
	}
	if append_stats:
		plugins["post_process"]["append_stats"] = True
	path = tmp_path / "contract.yaml"
	path.write_text(yaml.safe_dump({"name": "contract", "plugins": plugins}), encoding="utf-8")
	try:
		agent = await engine.load_agent_template(str(path)).instantiate(models=AgentModels(default=mock_llm))
		if append_stats:
			with pytest.raises(OutputContractError, match="max_output_chars"):
				await agent.run("hello")
		else:
			assert await agent.run("hello") == "hello"
	finally:
		await engine.close()

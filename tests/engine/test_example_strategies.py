"""Run example hosts with deterministic model responses. 使用离线模型验证示例宿主。"""

import runpy
from importlib import import_module
from pathlib import Path

import pytest

from axc_agent_engine.extensions.events import EventType
from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.models import AgentModels
from tests.docs.models import ScriptedModel
from tests.host import host_engine
from tests.planning.test_routing_integration import PLAN_CONTENT, RoutingProvider

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("0[1-5]_*/run.py")), ids=lambda path: path.parent.name)
async def test_official_example_host(path, monkeypatch, mock_llm, capsys):
	main = import_module(f"examples.{path.parent.name}.run").main
	provider = ScriptedModel(["offline reply"])
	await main(AgentModels(default=provider))
	assert "offline reply" in capsys.readouterr().out


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("0[6-7]_*/*.yaml")), ids=lambda path: path.stem)
async def test_sidecar_example_templates_select_official_auto(path, mock_llm):
	from axc_agent_engine.bundles.builtin import PORPlugin
	from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry

	registry = PluginRegistry()
	registry.register_plugin(PORPlugin)
	engine = host_engine(plugin_registry=registry)
	try:
		template = engine.load_agent_template(str(path))
		assert template.config.runtime.strategy == "por"
		assert template.config.plugins["por"].model_dump()["mode"] == "auto"
		agent = await template.instantiate(models=AgentModels(default=mock_llm))
		assert await agent.run("hello") == "hello"
	finally:
		await engine.close()


@pytest.mark.parametrize("strategy", ["single_reply", "por"])
async def test_custom_loop_example_selects_driver(strategy, monkeypatch):
	path = EXAMPLES / "08_custom_loop"
	monkeypatch.syspath_prepend(str(path))
	engine = import_module("examples.08_custom_loop.run").create_example_host()
	provider = RoutingProvider([{"content": PLAN_CONTENT}, {"content": "step"}, {"content": "summary"}])
	try:
		template = engine.load_agent_template(str(path / "agent.yaml"))
		overrides = {"runtime.strategy": "por"} if strategy == "por" else None
		agent = await template.instantiate(models=AgentModels(default=provider), overrides=overrides)
		events = [event async for event in agent.stream_run("example")]
		assert events[-1].type == EventType.DONE
		assert events[-1].content == (PLAN_CONTENT if strategy == "single_reply" else "summary")
		assert len(provider.requests) == (1 if strategy == "single_reply" else 3)
	finally:
		await engine.close()


async def test_example_stats_are_isolated_per_run(plugin_ctx):
	plugin = runpy.run_path(str(EXAMPLES / "05_custom_plugin" / "my_plugin.py"))["StatsPlugin"]()
	plugin.initialize({}, plugin_ctx)
	first, second = ExecutionContext(), ExecutionContext()
	await plugin.on_round_end(first, "", "", [{}])
	tool = plugin.get_tools()[0]
	assert (await tool.execute({}, {"exec_ctx": first})).content == {"total_tool_calls": 1}
	assert (await tool.execute({}, {"exec_ctx": second})).content == {"total_tool_calls": 0}

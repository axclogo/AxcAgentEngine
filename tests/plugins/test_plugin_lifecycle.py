"""Exercise the transaction at the real host boundary. 从真实宿主入口验证加载事务。"""

import pytest
import yaml

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.errors import PluginInitError
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.plugins.general.reasoning.por.plugin import PORPlugin
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
from tests.host import host_engine
from tests.manifests import behavior_manifest


def host(tmp_path, log, *, failure="", circular=False):
	class Dependency(BasePlugin):
		category = "capability"
		manifest = behavior_manifest("dep", dependencies=["child"] if circular else [])
		config_schema = config_schema([])

		def initialize(self, config, ctx):
			log.append("open dep")

		async def close(self):
			log.append("close dep")

	class Child(BasePlugin):
		category = "capability"
		cleanup_failed = failure == "init"
		manifest = behavior_manifest("child", dependencies=["dep"])
		config_schema = config_schema([])

		def initialize(self, config, ctx):
			log.append("open child")
			if failure == "init":
				raise ValueError("init failed")

		def get_tools(self):
			if failure == "tools":
				raise RuntimeError("tools failed")
			return []

		async def close(self):
			log.append("close child")
			if self.cleanup_failed:
				raise RuntimeError("cleanup failed")

	path = tmp_path / "agent.yaml"
	path.write_text(
		yaml.safe_dump(
			{
				"name": "lifecycle",
				"plugins": {"por": {"enabled": True}, "child": {"enabled": True}, "dep": {"enabled": True}},
			}
		)
	)
	registry = PluginRegistry()
	registry.register_plugins([PORPlugin, Child, Dependency])
	engine = host_engine(plugin_registry=registry)
	return engine, engine.load_agent_template(str(path))


async def test_initialization_and_close_respect_dependencies(tmp_path, mock_llm):
	log = []
	engine, template = host(tmp_path, log)
	agent = await template.instantiate(models=AgentModels(default=mock_llm))
	assert [name for name in agent.inspect().plugins if name != "por"] == ["dep", "child"]
	await engine.close()
	assert log == ["open dep", "open child", "close child", "close dep"]


@pytest.mark.parametrize("failure,expected", [("init", ExceptionGroup), ("tools", RuntimeError)])
async def test_rollback_in_same_loop_finishes_before_engine_close(tmp_path, mock_llm, failure, expected):
	log = []
	engine, template = host(tmp_path, log, failure=failure)
	with pytest.raises(expected, match="initialization and rollback" if failure == "init" else "tools failed"):
		await template.instantiate(models=AgentModels(default=mock_llm))
	assert engine.list_agents() == []
	if failure == "init":
		with pytest.raises(ExceptionGroup, match="Scope cleanup"):
			await engine.close()
		assert "close dep" not in log
		engine._plugin_registry._classes["child"].cleanup_failed = False
		await engine.close()
		assert log[-2:] == ["close child", "close dep"]
	else:
		await engine.close()
		assert log == ["open dep", "open child", "close child", "close dep"]


async def test_sync_failure_releases_before_return(tmp_path, mock_llm):
	log = []
	engine, template = host(tmp_path, log, failure="init")
	with pytest.raises(ExceptionGroup, match="initialization and rollback") as error:
		await template.instantiate(models=AgentModels(default=mock_llm))
	assert isinstance(error.value.exceptions[0], PluginInitError)
	assert log == ["open dep", "open child", "close child"]
	engine._plugin_registry._classes["child"].cleanup_failed = False
	await engine.close()
	assert log[-2:] == ["close child", "close dep"]


@pytest.mark.parametrize("circular", [True, False])
async def test_invalid_graph_has_no_init_side_effects(tmp_path, mock_llm, circular):
	log = []
	_, template = host(tmp_path, log, circular=circular)
	overrides = {} if circular else {"plugins.dep.enabled": False}
	with pytest.raises(PluginInitError, match="Circular|depends on"):
		await template.instantiate(models=AgentModels(default=mock_llm), overrides=overrides)
	assert log == []


async def test_async_instantiation_waits_for_rollback(tmp_path, mock_llm):
	log = []
	engine, template = host(tmp_path, log, failure="tools")
	with pytest.raises(RuntimeError, match="tools failed"):
		await template.instantiate(models=AgentModels(default=mock_llm))
	assert log == ["open dep", "open child", "close child", "close dep"]
	await engine.close()


def test_querying_schema_cannot_mutate_another_hosts_validation():
	from axc_agent_engine.bundles.builtin import PORPlugin

	registry = PluginRegistry()
	registry.register_plugin(PORPlugin)
	mode = next(f for f in registry.get_plugin_config_schema("por").fields if f.key == "mode")
	mode.enum.clear()
	other = PluginRegistry()
	other.register_plugin(PORPlugin)
	assert next(f for f in other.get_plugin_config_schema("por").fields if f.key == "mode").enum == [
		"por_first",
		"auto",
	]

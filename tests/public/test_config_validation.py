"""Static host validation does not construct agents or resources. 宿主静态校验不构造 Agent 或资源。"""

from copy import deepcopy

from axc_agent_engine.host import (
	AgentConfigIssue,
	CodeActPlugin,
	PluginCategory,
	PluginRegistry,
	ReActPlugin,
	create_host,
)


async def test_configuration_validation_and_strategy_metadata_are_side_effect_free():
	registry = PluginRegistry()

	def forbidden():
		raise AssertionError("Validation must not call plugin factories")

	registry.register_factory("react", forbidden, plugin_cls=ReActPlugin)
	registry.register_factory("codeact", forbidden, plugin_cls=CodeActPlugin)
	host = create_host(plugin_registry=registry)
	try:
		raw = {"name": "test", "runtime": {"strategy": "codeact"}, "system_prompt_file": "not-opened.txt"}
		before = deepcopy(raw)
		assert host.validate_agent_config(raw) == []
		assert raw == before and host.list_agents() == []
		declaration = registry.get_plugin_declaration("codeact")
		category: PluginCategory = declaration.category
		assert category == "strategy"
		assert declaration.required_resources == ("program.executor",)
		assert declaration.required_services == registry.get_plugin_manifest("codeact").requires
		issues = host.validate_agent_config({"runtime": {"max_rounds": -1}})
		assert all(isinstance(issue, AgentConfigIssue) for issue in issues)
		assert {issue.path for issue in issues} == {("name",), ("runtime", "max_rounds")}
		assert all(issue.code and issue.message for issue in issues)
		for config in (
			{"name": "test"},
			{"name": "test", "runtime": {"strategy": "missing"}},
			{"name": "test", "runtime": {"strategy": "react"}, "plugins": {"react": {"enabled": False}}},
			{"name": "test", "plugins": {"react": {"enabled": True}, "codeact": {"enabled": True}}},
			{"name": "test", "runtime": {"strategy": "react"}, "plugins": {"react": {"unknown": 1}}},
		):
			assert host.validate_agent_config(config)
	finally:
		await host.close()


async def test_non_strategy_is_reported_without_loading():
	from axc_agent_engine.host import HumanInTheLoopPlugin

	registry = PluginRegistry()
	registry.register_plugin(HumanInTheLoopPlugin)
	host = create_host(plugin_registry=registry)
	try:
		assert registry.get_plugin_declaration("human_in_the_loop").category == "capability"
		issues = host.validate_agent_config({"name": "test", "runtime": {"strategy": "human_in_the_loop"}})
		assert any(issue.code == "strategy_selection" for issue in issues)
	finally:
		await host.close()

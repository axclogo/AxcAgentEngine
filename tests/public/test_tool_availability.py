"""Build host configuration solely from static declarations. 仅用静态声明生成宿主工具配置。"""

import pytest

from axc_agent_engine.host import (
	BuiltinToolsPlugin,
	ConfigAvailability,
	PluginInitError,
	PluginRegistry,
	ToolDeclaration,
	ToolInvocation,
)


def declaration():
	registry = PluginRegistry()
	registry.register_plugin(BuiltinToolsPlugin)
	return registry.get_plugin_declaration("builtin_tools")


@pytest.mark.parametrize("deferred", [False, True])
async def test_declared_loadable_names_are_exactly_the_accepted_tools(deferred):
	names = [item.name for item in declaration().tools if item.loadable]
	assert set(names) == {
		"get_time",
		"file_read",
		"file_list",
		"file_grep",
		"file_glob",
		"file_tree",
		"file_info",
		"file_write",
		"file_append",
		"file_edit",
		"http_request",
		"python_exec",
		"shell",
		"pip_install",
		"artifact_read",
		"artifact_search",
		"artifact_page",
	}
	plugin = BuiltinToolsPlugin()
	try:
		plugin.initialize({"load": names, "defer": names if deferred else []})
		assert set(plugin._tools) == set(names)
		assert {item.name for item in plugin.get_tools()} == set(names) | ({"tool_search"} if deferred else set())
	finally:
		await plugin.close()


@pytest.mark.parametrize("field", ["load", "defer"])
async def test_conditional_tools_are_not_selectable_by_name(field):
	conditional = [item for item in declaration().tools if not item.loadable]
	assert [item.name for item in conditional] == ["tool_search"]
	invocation: ToolInvocation = conditional[0].invocation
	assert invocation == "agent"
	assert conditional[0].availability == ConfigAvailability("defer", operator="non_empty")
	plugin = BuiltinToolsPlugin()
	try:
		with pytest.raises(ValueError, match="tool_search"):
			plugin.initialize({field: [item.name for item in conditional]})
	finally:
		await plugin.close()


@pytest.mark.parametrize("kwargs,match", [({"loadable": 1}, "loadable"), ({"availability": "defer"}, "availability")])
def test_declarations_reject_unusable_availability_metadata(kwargs, match):
	with pytest.raises(PluginInitError, match=match):
		fields = {
			"description": "Return data.",
			"parameters": {"type": "object"},
			"invocation": "standalone",
			"availability": None,
			**kwargs,
		}
		ToolDeclaration("tool", "工具", "Tool", **fields)

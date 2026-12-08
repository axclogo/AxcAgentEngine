"""Deferred tools register before model activation. 延迟工具在模型激活前完成注册。"""

import json

import pytest

from axc_agent_engine.host import AgentModels, BuiltinToolsPlugin, PluginRegistry, ReActPlugin, create_host
from tests.docs.models import ScriptedModel, tool


def _configuration(registry, mode):
	if mode == "default":
		return {"defer": ["file_info"]}, {"get_time", "file_info", "tool_search"}
	if mode == "explicit":
		return {"load": ["file_list"], "defer": ["file_info"]}, {"file_list", "file_info", "tool_search"}
	names = [entry.name for entry in registry.get_plugin_declaration("builtin_tools").tools if entry.loadable]
	return {"load": names, "defer": names}, {*names, "tool_search"}


@pytest.mark.parametrize("mode", ["default", "explicit", "all_deferred"])
async def test_deferred_tool_real_host_activation_execution_and_hiding(tmp_path, mode):
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, BuiltinToolsPlugin])
	config, expected = _configuration(registry, mode)
	path = tmp_path / "agent.yaml"
	path.write_text(
		json.dumps(
			{
				"name": "deferred",
				"runtime": {"workspace": str(tmp_path), "allowed_capabilities": ["file_read"]},
				"plugins": {"react": {"enabled": True}, "builtin_tools": {"enabled": True, **config}},
			}
		)
	)
	evidence = tmp_path / "evidence.txt"
	evidence.write_text("host-owned-evidence")
	model = ScriptedModel(
		[
			[tool("tool_search", {"query": "file_info"}, "search-1")],
			[tool("file_info", {"path": "evidence.txt"}, "info-1")],
			[tool("tool_search", {"query": "file_info"}, "search-2")],
			[tool("file_info", {"path": "evidence.txt"}, "info-2")],
			"done",
		]
	)
	host = create_host(plugin_registry=registry)
	try:
		agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
		assert {entry.declaration.name for entry in agent.tools.list_tools()} == expected
		assert await agent.run("inspect evidence twice") == "done"
		visible = [{entry["function"]["name"] for entry in request[1]} for request in model.requests]
		assert ["file_info" in names for names in visible] == [False, True, False, True, False]
		if mode == "all_deferred":
			assert visible[0] == {"tool_search"}
		messages = model.requests[-1][0]
		results = [json.loads(item["content"]) for item in messages if item.get("tool_call_id") in {"info-1", "info-2"}]
		assert len(results) == 2 and all(item["size"] == evidence.stat().st_size for item in results)
	finally:
		await host.close()
	assert evidence.read_text() == "host-owned-evidence"

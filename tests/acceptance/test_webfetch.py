"""Exercise webfetch through public host composition and Agent execution. 通过公开宿主装配与 Agent 执行验收 webfetch。"""

import httpx

from axc_agent_engine.host import AgentModels, PluginRegistry, ReActPlugin, WebFetchPlugin, create_host
from axc_agent_engine.plugin_support import http_policy
from axc_agent_engine.plugins.general.integration.webfetch import plugin as webfetch_plugin
from axc_agent_engine.plugins.general.integration.webfetch.client import WebFetchClient
from tests.docs.models import ScriptedModel, tool


async def test_host_runs_webfetch_tool_and_returns_markdown(tmp_path, monkeypatch):
	monkeypatch.setattr(http_policy, "resolve_host_ips", lambda host: ["93.184.216.34"])
	client = WebFetchClient(
		transport=httpx.MockTransport(
			lambda request: httpx.Response(
				200,
				text="<h1>Docs</h1><p>Read <strong>carefully</strong>.</p>",
				headers={"content-type": "text/html"},
			)
		)
	)
	monkeypatch.setattr(webfetch_plugin, "WebFetchClient", lambda: client)
	model = ScriptedModel([[tool("webfetch", {"url": "https://example.test/docs"})], "fetched"])
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, WebFetchPlugin])
	host = create_host(plugin_registry=registry)
	path = tmp_path / "agent.yaml"
	path.write_text(
		"name: fetch\nruntime: {allowed_capabilities: [webfetch_read]}\n"
		"plugins: {react: {enabled: true}, webfetch: {enabled: true}}\n"
	)
	try:
		agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
		assert await agent.run("fetch docs") == "fetched"
	finally:
		await host.close()
	tool_message = next(message for message in model.requests[-1][0] if message["role"] == "tool")
	assert "# Docs" in tool_message["content"] and "**carefully**" in tool_message["content"]
	assert not model.closed


async def test_capability_denial_prevents_network_request(tmp_path, monkeypatch):
	monkeypatch.setattr(http_policy, "resolve_host_ips", lambda host: ["93.184.216.34"])
	calls = []

	def handler(request):
		calls.append(str(request.url))
		return httpx.Response(200, text="unexpected", headers={"content-type": "text/plain"})

	client = WebFetchClient(transport=httpx.MockTransport(handler))
	monkeypatch.setattr(webfetch_plugin, "WebFetchClient", lambda: client)
	model = ScriptedModel([[tool("webfetch", {"url": "https://example.test/docs"})], "blocked"])
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, WebFetchPlugin])
	host = create_host(plugin_registry=registry)
	path = tmp_path / "agent.yaml"
	path.write_text(
		"name: fetch\nruntime: {allowed_capabilities: []}\n"
		"plugins: {react: {enabled: true}, webfetch: {enabled: true}}\n"
	)
	try:
		agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
		assert await agent.run("fetch docs") == "blocked"
	finally:
		await host.close()
	assert calls == []
	tool_message = next(message for message in model.requests[-1][0] if message["role"] == "tool")
	assert "webfetch_read" in tool_message["content"]

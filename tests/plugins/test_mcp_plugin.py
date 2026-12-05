"""Tests for the MCP plugin support layer."""

from __future__ import annotations

import asyncio
import sys

import pytest

from axc_agent_engine.adapters.storage.artifact_store import InMemoryArtifactStore
from axc_agent_engine.extensions import PluginContext
from axc_agent_engine.host import MCPPlugin
from axc_agent_engine.plugins.general.integration.mcp._support.normalization import normalize_call_result
from axc_agent_engine.plugins.general.integration.mcp.host import (
	MCPApplicationError,
	MCPConnection,
	MCPConnectionConfig,
	MCPTool,
)
from axc_agent_engine.plugins.runtime.tool_runtime.tools.registry import ToolRegistry

SERVER_CODE = r"""
import json
import sys

for line in sys.stdin:
    req = json.loads(line)
    method = req.get("method")
    if method == "initialize":
        result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name":"fixture","version":"1"}}
    elif method.startswith("notifications/"):
        continue
    elif method == "tools/list":
        result = {"tools": [
            {"name": "echo", "description": "Echo", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}, "annotations": {"readOnlyHint": True}},
            {"name": "write", "description": "Write", "inputSchema": {"type": "object", "properties": {}}, "annotations": {"destructiveHint": True}},
            {"name": "large", "description": "Large", "inputSchema": {"type": "object", "properties": {}}},
        ]}
    elif method == "tools/call":
        name = req.get("params", {}).get("name", "")
        text = req.get("params", {}).get("arguments", {}).get("text", "")
        if text == "reject":
            result = {"isError": True, "content": [{"type": "text", "text": "lookup rejected"}]}
        elif text == "mixed":
            result = {"content": [{"type": "text", "text": "caption"}, {"type": "image", "data": "eA==", "mimeType": "image/png"}], "structuredContent": {"count": 1}}
        elif name == "large":
            result = {"content": [{"type": "text", "text": "x" * 200}]}
        else:
            result = {"content": [{"type": "text", "text": name + ":" + text}]}
    else:
        result = {}
    print(json.dumps({"jsonrpc": "2.0", "id": req.get("id"), "result": result}), flush=True)
"""


async def test_mcp_connection_lists_and_calls_stdio_tool():
	config = MCPConnectionConfig(name="local", transport="stdio", command=sys.executable, args=["-c", SERVER_CODE])
	conn = MCPConnection(config)
	try:
		await conn.connect()
		tools = await conn.list_tools()
		result = await conn.call_tool("echo", {"text": "ok"})
		with pytest.raises(MCPApplicationError, match="lookup rejected"):
			await conn.call_tool("echo", {"text": "reject"})
		assert await conn.call_tool("echo", {"text": "after rejection"}) == "echo:after rejection"
	finally:
		await conn.close()

	assert isinstance(tools[0], MCPTool) and tools[0].name == "echo"
	assert result == "echo:ok"


async def test_mcp_plugin_registers_namespaced_tools():
	ctx = PluginContext()
	ctx.tool_registry = ToolRegistry()
	plugin = MCPPlugin()
	plugin.initialize(
		{
			"servers": [{"name": "local", "command": sys.executable, "args": ["-c", SERVER_CODE]}],
		},
		ctx,
	)
	try:
		await plugin.on_execution_start(None)
		tools = plugin.get_tools()
		echo = next(tool for tool in tools if tool.name == "mcp.local.echo")
		result = await echo.execute({"text": "ok"}, {})
	finally:
		await plugin.close()

	assert echo.name == "mcp.local.echo"
	assert ctx.tool_registry.get("mcp.local.echo") is not None
	assert result.content == "echo:ok"


def test_normalize_call_result_preserves_non_text_content():
	result = normalize_call_result({"content": [{"type": "image", "data": "x"}]})

	assert result == [{"type": "image", "data": "x"}]


async def test_mcp_plugin_initialization_is_idempotent():
	ctx = PluginContext()
	ctx.tool_registry = ToolRegistry()
	plugin = MCPPlugin()
	plugin.initialize(
		{
			"servers": [{"name": "local", "command": sys.executable, "args": ["-c", SERVER_CODE]}],
		},
		ctx,
	)
	try:
		await plugin.on_execution_start(None)
		first_count = len(plugin.get_tools())
		await plugin.on_execution_start(None)
	finally:
		await plugin.close()

	assert first_count == 3
	assert len(plugin.get_tools()) == 3


async def test_mcp_plugin_filters_and_sets_risk_metadata():
	ctx = PluginContext()
	ctx.tool_registry = ToolRegistry()
	plugin = MCPPlugin()
	plugin.initialize(
		{
			"allowed_tools": ["mcp.local.echo", "mcp.local.write"],
			"tool_overrides": {
				"mcp.local.write": {
					"read_only": False,
					"risk_level": "dangerous",
					"capability": "mcp_write",
					"timeout": 7,
				},
			},
			"servers": [{"name": "local", "command": sys.executable, "args": ["-c", SERVER_CODE]}],
		},
		ctx,
	)
	try:
		await plugin.on_execution_start(None)
		tools = {tool.name: tool for tool in plugin.get_tools()}
	finally:
		await plugin.close()

	assert set(tools) == {"mcp.local.echo", "mcp.local.write"}
	assert tools["mcp.local.echo"].is_read_only is True
	assert tools["mcp.local.echo"].risk_level == "safe"
	assert tools["mcp.local.write"].is_read_only is False
	assert tools["mcp.local.write"].risk_level == "dangerous"
	assert tools["mcp.local.write"].capability == "mcp_write"
	assert tools["mcp.local.write"].timeout == 7


async def test_mcp_plugin_accepts_short_tool_filter_names():
	ctx = PluginContext()
	ctx.tool_registry = ToolRegistry()
	plugin = MCPPlugin()
	plugin.initialize(
		{
			"allowed_tools": ["echo"],
			"servers": [{"name": "local", "command": sys.executable, "args": ["-c", SERVER_CODE]}],
		},
		ctx,
	)
	try:
		await plugin.on_execution_start(None)
		tools = {tool.name for tool in plugin.get_tools()}
	finally:
		await plugin.close()

	assert tools == {"mcp.local.echo"}


async def test_mcp_connection_serializes_concurrent_stdio_requests():
	conn = MCPConnection({"name": "local", "command": sys.executable, "args": ["-c", SERVER_CODE]})
	try:
		await conn.connect()
		results = await asyncio.gather(
			conn.call_tool("echo", {"text": "a"}),
			conn.call_tool("echo", {"text": "b"}),
		)
	finally:
		await conn.close()

	assert results == ["echo:a", "echo:b"]


async def test_mcp_large_result_externalized():
	ctx = PluginContext()
	ctx.tool_registry = ToolRegistry()
	plugin = MCPPlugin()
	plugin.initialize(
		{
			"max_result_bytes": 10,
			"servers": [{"name": "local", "command": sys.executable, "args": ["-c", SERVER_CODE]}],
		},
		ctx,
	)
	store = InMemoryArtifactStore()
	try:
		await plugin.on_execution_start(None)
		tool = next(tool for tool in plugin.get_tools() if tool.name == "mcp.local.large")
		result = await tool.execute({}, {"artifact_store": store})
	finally:
		await plugin.close()

	assert result.artifacts
	assert result.content["externalized"] is True
	assert (await store.read_artifact(result.artifacts[0].id, limit=3)).content == "xxx"


async def test_mcp_large_result_externalize_failure_propagates():
	class FailingStore:
		async def write_text(self, content, metadata=None, *, kind="text", lifetime=None):
			raise RuntimeError("store down")

	ctx = PluginContext()
	ctx.tool_registry = ToolRegistry()
	plugin = MCPPlugin()
	plugin.initialize(
		{
			"max_result_bytes": 10,
			"servers": [{"name": "local", "command": sys.executable, "args": ["-c", SERVER_CODE]}],
		},
		ctx,
	)
	try:
		await plugin.on_execution_start(None)
		tool = next(tool for tool in plugin.get_tools() if tool.name == "mcp.local.large")
		with pytest.raises(RuntimeError, match="store down"):
			await tool.execute({}, {"artifact_store": FailingStore()})
	finally:
		await plugin.close()


async def test_mcp_duplicate_server_does_not_keep_partial_tools():
	ctx = PluginContext()
	ctx.tool_registry = ToolRegistry()
	plugin = MCPPlugin()
	plugin.initialize(
		{
			"servers": [
				{"name": "dup", "command": sys.executable, "args": ["-c", SERVER_CODE]},
				{"name": "dup", "command": sys.executable, "args": ["-c", SERVER_CODE]},
			],
		},
		ctx,
	)
	try:
		try:
			await plugin.on_execution_start(None)
		except RuntimeError:
			pass
		tools = plugin.get_tools()
	finally:
		await plugin.close()

	assert [tool.name for tool in tools] == ["mcp.dup.echo", "mcp.dup.write", "mcp.dup.large"]


async def test_cancelled_discovery_joins_current_sdk_session_and_can_retry(monkeypatch):
	plugin = MCPPlugin()
	plugin.initialize(
		{"servers": [{"name": "local", "command": sys.executable, "args": ["-c", SERVER_CODE]}]}, PluginContext()
	)
	started = asyncio.Event()
	owners = []

	async def wait_for_tools(connection):
		owners.append(connection._owner)
		started.set()
		await asyncio.Event().wait()

	try:
		async with asyncio.timeout(4):
			with monkeypatch.context() as patch:
				patch.setattr(MCPConnection, "list_tools", wait_for_tools)
				task = asyncio.create_task(plugin.on_execution_start(None))
				await started.wait()
				task.cancel()
				assert isinstance((await asyncio.gather(task, return_exceptions=True))[0], asyncio.CancelledError)
				assert owners[0].done()
			await plugin.on_execution_start(None)
			assert len(plugin.get_tools()) == 3
	finally:
		await plugin.close()


async def test_mcp_connection_preserves_mixed_structured_content():
	conn = MCPConnection(MCPConnectionConfig(command=sys.executable, args=["-c", SERVER_CODE]))
	try:
		await conn.connect()
		result = await conn.call_tool("echo", {"text": "mixed"})
		assert result["content"][1]["type"] == "image"
		assert result["content"][0]["text"] == "caption"
		assert result["structuredContent"] == {"count": 1}
	finally:
		await conn.close()


async def test_host_mcp_artifact_failure_stops_run_and_reopens_cleanly(tmp_path):
	import json

	from axc_agent_engine.host import AgentModels, HostServices, PluginRegistry, ReActPlugin, create_host
	from tests.docs.models import ScriptedModel, tool

	class FailingStore(InMemoryArtifactStore):
		fail = True

		async def write_text(self, content, metadata=None, *, kind="text", lifetime=None):
			if self.fail:
				raise OSError("artifact storage full")
			return await super().write_text(content, metadata, kind=kind, lifetime=lifetime)

	store = FailingStore()
	registry = PluginRegistry()
	registry.register_plugins((ReActPlugin, MCPPlugin))
	path = tmp_path / "mcp.json"
	path.write_text(
		json.dumps(
			{
				"name": "mcp-audit",
				"plugins": {
					"react": {"enabled": True},
					"mcp": {
						"enabled": True,
						"max_result_bytes": 10,
						"servers": [{"name": "local", "command": sys.executable, "args": ["-c", SERVER_CODE]}],
					},
				},
			}
		)
	)
	host = create_host(plugin_registry=registry, services=HostServices(artifact_store=store))
	try:
		model = ScriptedModel([[tool("mcp.local.large", {})], "must not run"])
		agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
		with pytest.raises(OSError, match="artifact storage full"):
			await agent.run("fetch")
		assert len(model.requests) == 1
		await host.unload_agent("mcp-audit")
		store.fail = False
		model = ScriptedModel([[tool("mcp.local.large", {})], "stored"])
		agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
		assert await agent.run("fetch") == "stored"
		result = next(item for item in model.requests[-1][0] if item.get("role") == "tool")
		payload, _ = json.JSONDecoder().raw_decode(result["content"])
		assert payload["externalized"] is True
		assert (await store.read_artifact(payload["artifact_id"])).content == "x" * 200
	finally:
		await host.close()

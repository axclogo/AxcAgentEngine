"""MCP plugin - connects Model Context Protocol servers as optional tools. 通过 MCP 接入可选的远程工具。"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from sys import exception
from typing import TYPE_CHECKING, Any, cast

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.declarations import DeclarationRisk, ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.kernel import load_manifest
from axc_agent_engine.plugin_support.common import (
	artifact_store_from_context,
	externalize_text,
	strict_bounded_int,
)
from axc_agent_engine.plugins.general.integration.mcp._support import MCPConnection, MCPTool
from axc_agent_engine.plugins.general.integration.mcp._support.lifecycle import cleanup_failed_operation
from axc_agent_engine.plugins.general.integration.mcp._support.models import MCPApplicationError
from axc_agent_engine.plugins.general.integration.mcp.config_schema import MCP_CONFIG_SCHEMA

if TYPE_CHECKING:
	from axc_agent_engine.extensions.context import PluginContext
	from axc_agent_engine.extensions.execution import ExecutionContext

logger = logging.getLogger(__name__)


class MCPToolFactory:
	def __init__(self, plugin: MCPPlugin) -> None:
		self.plugin = plugin

	def to_tool_definition(self, server_name: str, tool: MCPTool) -> ToolDefinition:
		plugin = self.plugin
		tool_name = f"mcp.{server_name}.{tool.name}"
		override = plugin._tool_override(tool_name, server_name, tool.name)
		read_only = bool(
			override.get("read_only", _read_only_from_annotations(tool.annotations, plugin._default_read_only))
		)
		risk_level = str(
			override.get("risk_level", _risk_from_annotations(tool.annotations, plugin._default_risk_level))
		)
		capability = str(override.get("capability", plugin._default_capability))
		timeout = strict_bounded_int(override.get("timeout", 120), 1, 3600, f"mcp.tool_overrides.{tool_name}.timeout")
		declaration = ToolDeclaration(
			tool_name,
			f"MCP 工具：{tool.name}",
			f"MCP tool: {tool.name}",
			capability,
			cast(DeclarationRisk, risk_level),
			description=tool.description,
			parameters=tool.input_schema,
			invocation="agent",
			availability=None,
		)
		return ToolDefinition.from_declaration(
			declaration,
			ToolExecution(
				is_read_only=read_only,
				timeout=timeout,
				execute=plugin._make_execute_fn(server_name, tool.name),
			),
		)


class MCPDiscoveryService:
	def __init__(self, plugin: MCPPlugin) -> None:
		self.plugin = plugin

	async def initialize(self) -> None:
		self.plugin._tools = []
		seen_tool_names: set[str] = set()
		for server_config in self.plugin._servers:
			await self._discover_server(server_config, seen_tool_names)
		self.plugin._initialized = True

	async def _discover_server(self, config: dict, seen: set[str]) -> None:
		plugin = self.plugin
		name = config.get("name", "unnamed")
		start = time.monotonic()
		tools: list[ToolDefinition] = []
		complete = False
		try:
			if name in plugin._connections:
				raise RuntimeError(f"Duplicate MCP server name: {name}")
			conn = MCPConnection(config)
			plugin._connections[name] = conn
			await conn.connect()
			for tool in await conn.list_tools():
				definition = plugin._to_tool_definition(name, tool)
				if not plugin._tool_allowed(definition.name):
					continue
				if definition.name in seen or any(existing.name == definition.name for existing in tools):
					raise RuntimeError(f"Duplicate MCP tool name: {definition.name}")
				tools.append(definition)
			seen.update(tool.name for tool in tools)
			plugin._tools.extend(tools)
			logger.info("[mcp] connected to %s", name)
			complete = True
		finally:
			error = None if complete else exception()
			plugin._health[name] = {
				"connected": error is None,
				"tools": len(tools) if error is None else 0,
				"latency_ms": int((time.monotonic() - start) * 1000),
				"error": str(error) if error is not None else "",
			}


class MCPOutputPresenter:
	def __init__(self, plugin: MCPPlugin) -> None:
		self.plugin = plugin

	async def externalize_large_output(self, output, context: dict):
		plugin = self.plugin
		content, ref = await externalize_text(
			output._content_as_str(),
			artifact_store_from_context(context),
			plugin._max_result_bytes,
			{"source": "mcp", "content_type": output.content_type},
		)
		if ref is None:
			return output
		output.artifacts.append(ref)
		output.content = content
		output.content_type = "json"
		return output


class MCPPlugin(BasePlugin):
	category = "resource"
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	priority = 30
	config_schema = MCP_CONFIG_SCHEMA
	tool_declarations = ()
	capability_declarations = ()
	dynamic_tools = True

	def initialize(self, config: dict, plugin_ctx: PluginContext) -> None:
		super().initialize(config, plugin_ctx)
		self._servers = config.get("servers", [])
		self._allowed_tools = set(config.get("allowed_tools", []))
		self._denied_tools = set(config.get("denied_tools", []))
		self._tool_overrides = config.get("tool_overrides", {})
		self._default_capability = str(config.get("capability", ""))
		self._default_risk_level = str(config.get("risk_level", "moderate"))
		self._default_read_only = bool(config.get("read_only", False))
		self._max_result_bytes = strict_bounded_int(
			config.get("max_result_bytes", 512_000),
			1,
			10 * 1024 * 1024,
			"mcp.max_result_bytes",
		)
		self._connections: dict[str, MCPConnection] = {}
		self._tools: list[ToolDefinition] = []
		self._health: dict[str, dict[str, Any]] = {}
		self._initialized = False
		self._init_lock = asyncio.Lock()
		self._tool_factory = MCPToolFactory(self)
		self._discovery = MCPDiscoveryService(self)
		self._presenter = MCPOutputPresenter(self)

	def get_tools(self) -> list[ToolDefinition]:
		return self._tools

	async def on_execution_start(self, exec_ctx: ExecutionContext) -> None:
		async with self._init_lock:
			if self._initialized or not self._servers:
				return
			if self._connections:
				raise RuntimeError("MCP cleanup is incomplete; close remaining connections before reinitializing")
			complete = False
			try:
				await self._async_initialize()
				registry = self._plugin_ctx.tool_registry if self._plugin_ctx else None
				if registry and self._tools:
					registry.register_late_many(self._tools, plugin_name=self.name, reason="mcp_tool_discovery")
					logger.info("[mcp] registered %s tools", len(self._tools))
				complete = True
			finally:
				if not complete and (error := exception()) is not None:
					await cleanup_failed_operation(error, self._close_connections)

	async def close(self) -> None:
		async with self._init_lock:
			await self._close_connections()
		self._health.clear()

	async def _close_connections(self) -> None:
		self._initialized = False
		connections = list(self._connections.items())
		results = await asyncio.gather(*(conn.close() for _, conn in connections), return_exceptions=True)
		errors: list[BaseException] = []
		for (name, _), result in zip(connections, results, strict=True):
			if isinstance(result, BaseException):
				result.add_note(f"MCP server: {name}")
				errors.append(result)
			else:
				del self._connections[name]
		if errors:
			raise BaseExceptionGroup("MCP connections failed to close", errors)

	async def _async_initialize(self) -> None:
		await self._discovery.initialize()

	def _to_tool_definition(self, server_name: str, tool: MCPTool) -> ToolDefinition:
		return self._tool_factory.to_tool_definition(server_name, tool)

	def _make_execute_fn(self, server_name: str, tool_name: str):
		async def _execute(args: dict, context: dict):
			from axc_agent_engine.extensions.tool_output import ToolOutput

			conn = self._connections.get(server_name)
			if not conn:
				raise RuntimeError(f"MCP Server '{server_name}' 未连接")
			full_name = f"mcp.{server_name}.{tool_name}"
			override = self._tool_override(full_name, server_name, tool_name)
			retryable = bool(override.get("retryable", False))
			start = time.time()
			try:
				result: Any = await conn.call_tool(tool_name, args, retryable=retryable)
			except MCPApplicationError as error:
				return ToolOutput.error(str(error))
			duration_ms = int((time.time() - start) * 1000)
			if isinstance(result, str):
				output = ToolOutput.text(result, summary=f"mcp:{server_name}.{tool_name} 返回文本")
			else:
				output = ToolOutput.json_output(result, summary=f"mcp:{server_name}.{tool_name} 返回 JSON")
			output.metadata.update({"server": server_name, "tool": tool_name, "duration_ms": duration_ms})
			return await self._externalize_large_output(output, context)

		return _execute

	def _tool_allowed(self, tool_name: str) -> bool:
		keys = _tool_keys(tool_name)
		if self._allowed_tools and not (self._allowed_tools & keys):
			return False
		return not (self._denied_tools & keys)

	def _tool_override(self, full_name: str, server_name: str, tool_name: str) -> dict[str, Any]:
		override = self._tool_overrides.get(full_name)
		if override is None:
			override = self._tool_overrides.get(f"{server_name}.{tool_name}")
		if override is None:
			override = self._tool_overrides.get(tool_name)
		return override if isinstance(override, dict) else {}

	async def _externalize_large_output(self, output, context: dict):
		return await self._presenter.externalize_large_output(output, context)

	def health(self) -> dict[str, dict[str, Any]]:
		return dict(self._health)


def _read_only_from_annotations(annotations: dict[str, Any], default: bool) -> bool:
	if not isinstance(annotations, dict):
		return default
	if "readOnlyHint" in annotations:
		return bool(annotations.get("readOnlyHint"))
	return default


def _risk_from_annotations(annotations: dict[str, Any], default: str) -> str:
	if not isinstance(annotations, dict):
		return default
	if annotations.get("destructiveHint") or annotations.get("openWorldHint"):
		return "dangerous"
	if annotations.get("readOnlyHint"):
		return "safe"
	return default


def _tool_keys(full_name: str) -> set[str]:
	parts = full_name.split(".")
	if len(parts) >= 3 and parts[0] == "mcp":
		return {full_name, ".".join(parts[1:]), parts[-1]}
	return {full_name}

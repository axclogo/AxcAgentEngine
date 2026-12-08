"""BuiltinTools plugin shell. 内置工具插件入口。"""

from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.risk import SHELL_RISK_CLASSIFIER
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.kernel import load_manifest
from axc_agent_engine.plugins.general.integration.builtin_tools.config_schema import BUILTIN_TOOLS_CONFIG_SCHEMA
from axc_agent_engine.plugins.general.integration.builtin_tools.declarations import (
	CAPABILITY_DECLARATIONS,
	TOOL_DECLARATIONS,
)

from .registry import DEFAULT_TOOL_NAMES
from .tool_definitions import builtin_tool_definitions

if TYPE_CHECKING:
	from axc_agent_engine.extensions.execution import ExecutionContext


class BuiltinToolsPlugin(BasePlugin):
	category = "capability"
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	services = (SHELL_RISK_CLASSIFIER,)
	priority = 30
	config_schema = BUILTIN_TOOLS_CONFIG_SCHEMA
	tool_declarations = TOOL_DECLARATIONS
	capability_declarations = CAPABILITY_DECLARATIONS

	def initialize(self, config: dict, plugin_ctx: Any = None) -> None:  # type: ignore[override]
		self._set_declaration_context(config)
		self._load: list[str] = config.get("load", [])
		self._defer: list[str] = config.get("defer", [])
		self._plugin_ctx: Any = plugin_ctx
		self._tools = builtin_tool_definitions()
		limit = config.get("diff_max_bytes", 200 * 1024)
		if type(limit) is not int or limit < 1:
			raise ValueError("diff_max_bytes must be a positive integer")
		for tool in self._tools.values():
			if tool.preview is not None:
				tool.execute = partial(_file_call, tool.execute, limit)
				tool.preview = partial(_file_call, tool.preview, limit)
		_validate_tool_names(self._load, self._tools, "builtin_tools.load")
		_validate_tool_names(self._defer, self._tools, "builtin_tools.defer")

	def _active_deferred_for(self, exec_ctx: "ExecutionContext") -> set[str]:
		"""Return the currently active deferred tool names for this execution. 读取本次运行中已启用的延迟加载工具名。"""
		state = exec_ctx.get_plugin_state(self.name, lambda: {"active_deferred": set()})
		active = state.setdefault("active_deferred", set())
		if not isinstance(active, set):
			active = set(active)
			state["active_deferred"] = active
		return active

	async def on_execution_start(self, exec_ctx: "ExecutionContext") -> None:
		"""Initialize deferred tool state for the execution. 为本次运行初始化延迟加载工具的状态。"""
		exec_ctx.get_plugin_state(self.name, dict)["active_deferred"] = set()

	def get_tools(self) -> list[ToolDefinition]:
		tools: list[ToolDefinition] = []
		names_to_load = list(self._load or DEFAULT_TOOL_NAMES)
		names_to_load.extend(name for name in self._defer if name not in names_to_load)
		for name in names_to_load:
			tool = self._tools[name]
			if name in self._defer:
				tools.append(replace(tool, deferred=True))
			else:
				tools.append(tool)
		if self._defer:
			declaration = next(item for item in TOOL_DECLARATIONS if item.name == "tool_search")
			tools.append(
				ToolDefinition.from_declaration(
					declaration, ToolExecution(execute=self._tool_search, is_read_only=True)
				)
			)
		return tools

	def pre_llm_call(
		self,
		exec_ctx: "ExecutionContext",
		messages: list[dict],
		tools: list[dict] | None,
	) -> tuple[list[dict], list[dict] | None]:
		"""Dynamically inject activated deferred tool schemas. 按需提供已启用工具的参数定义。"""
		active = self._active_deferred_for(exec_ctx)
		if not active or not tools:
			return messages, tools
		for name in active:
			tool = self._tools[name]
			schema = tool.to_openai_schema()
			if not any(t.get("function", {}).get("name") == name for t in tools):
				tools.append(schema)
		return messages, tools

	async def post_tool_call(
		self,
		exec_ctx: "ExecutionContext",
		tool_name: str,
		arguments: dict,
		result: "ToolOutput",
		duration_ms: int,
	) -> "ToolOutput":
		"""Deactivate a deferred tool after it was used. 使用后停用延迟加载的工具。"""
		active = self._active_deferred_for(exec_ctx)
		active.discard(tool_name)
		return result

	async def _tool_search(self, args: dict, context: dict) -> ToolOutput:
		"""Search and activate deferred tools. 搜索并启用延迟加载的工具。"""
		query = args.get("query", "").lower()
		exec_ctx = context.get("exec_ctx")
		active = self._active_deferred_for(exec_ctx) if exec_ctx else set()
		results = []
		for name in self._defer:
			tool = self._tools[name]
			if query in name.lower() or query in tool.description.lower():
				active.add(name)
				results.append({"name": name, "description": tool.description})
		return ToolOutput.json_output(
			{"tools": results, "message": "工具已激活，可用于下一次调用" if results else "未找到匹配工具"},
			summary=f"找到 {len(results)} 个工具",
		)


def _validate_tool_names(names: list[str], tools: dict[str, ToolDefinition], field: str) -> None:
	unknown = [name for name in names if name not in tools]
	if unknown:
		raise ValueError(f"{field} contains unknown builtin tools: {', '.join(unknown)}")


async def _file_call(execute: Any, limit: int, args: dict, context: dict) -> ToolOutput:
	return await execute(args, {**context, "diff_max_bytes": limit})

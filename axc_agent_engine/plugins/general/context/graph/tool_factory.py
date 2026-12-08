"""Graph tool schema factory. 构建图工具的参数定义。"""

from typing import Any

from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition

from .utils import GraphToolPolicy, graph_tool


class GraphToolFactory:
	def __init__(self, declarations: tuple[ToolDeclaration, ...], handlers: dict[str, Any]) -> None:
		self._declarations = {item.name: item for item in declarations}
		self._handlers = handlers

	def tools(self) -> list[ToolDefinition]:
		return [
			self._tool("graph_search", True),
			self._tool("graph_upsert_entity", False),
			self._tool("graph_upsert_relation", False),
			self._tool("graph_get_entity", True),
			self._tool("graph_get_relation", True),
			self._tool("graph_list_entities", True),
			self._tool("graph_delete_entity", False),
			self._tool("graph_list_relations", True),
			self._tool("graph_delete_relation", False),
			self._tool("graph_status", True),
			self._tool("graph_reload_sources", False),
			self._tool("graph_export", True),
		]

	def _tool(self, name: str, is_read_only: bool) -> ToolDefinition:
		return graph_tool(
			self._declarations[name],
			self._handlers[name],
			policy=GraphToolPolicy(is_read_only=is_read_only),
		)

"""Graph tool schema factory. 构建图工具的参数定义。"""

from typing import Any

from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.plugins.general.context.graph.utils import GraphToolPolicy

from ._config import GraphConfig
from .utils import graph_tool


class GraphToolFactory:
	def __init__(self, config: GraphConfig, handlers: dict[str, Any]) -> None:
		self._config = config
		self._handlers = handlers

	def tools(self) -> list[ToolDefinition]:
		return [
			self._graph_search_definition(),
			self._graph_upsert_entity_definition(),
			self._graph_upsert_relation_definition(),
			self._graph_get_entity_definition(),
			self._graph_get_relation_definition(),
			self._graph_list_entities_definition(),
			self._graph_delete_entity_definition(),
			self._graph_list_relations_definition(),
			self._graph_delete_relation_definition(),
			self._graph_status_definition(),
			self._graph_reload_sources_definition(),
			self._graph_export_definition(),
		]

	def _graph_search_definition(self) -> ToolDefinition:
		return graph_tool(
			name="graph_search",
			properties={
				"query": {"type": "string", "description": "搜索关键词"},
				"depth": {"type": "integer", "description": "关系展开深度", "default": 1},
				"limit": {"type": "integer", "description": "返回实体数量", "default": self._config.default_limit},
			},
			required=["query"],
			execute=self._handlers["graph_search"],
			policy=GraphToolPolicy(is_read_only=True, capability="graph_read", risk_level="safe"),
		)

	def _graph_upsert_entity_definition(self) -> ToolDefinition:
		return graph_tool(
			name="graph_upsert_entity",
			properties={
				"name": {"type": "string", "description": "实体名称"},
				"entity_type": {"type": "string", "description": "实体类型", "default": "concept"},
				"description": {"type": "string", "description": "实体描述", "default": ""},
				"aliases": {"type": "array", "items": {"type": "string"}, "description": "别名列表"},
				"metadata": {"type": "object", "description": "可选元数据", "default": {}},
			},
			required=["name"],
			execute=self._handlers["graph_upsert_entity"],
			policy=GraphToolPolicy(is_read_only=False, capability="graph_write", risk_level="moderate"),
		)

	def _graph_upsert_relation_definition(self) -> ToolDefinition:
		return graph_tool(
			name="graph_upsert_relation",
			properties={
				"source": {"type": "string", "description": "源实体名称"},
				"target": {"type": "string", "description": "目标实体名称"},
				"relation_type": {"type": "string", "description": "关系类型", "default": "RELATED_TO"},
				"description": {"type": "string", "description": "关系描述", "default": ""},
				"metadata": {"type": "object", "description": "可选元数据", "default": {}},
			},
			required=["source", "target"],
			execute=self._handlers["graph_upsert_relation"],
			policy=GraphToolPolicy(is_read_only=False, capability="graph_write", risk_level="moderate"),
		)

	def _graph_get_entity_definition(self) -> ToolDefinition:
		return graph_tool(
			name="graph_get_entity",
			properties={"entity_id": {"type": "string", "description": "实体 ID"}},
			required=["entity_id"],
			execute=self._handlers["graph_get_entity"],
			policy=GraphToolPolicy(is_read_only=True, capability="graph_read", risk_level="safe"),
		)

	def _graph_get_relation_definition(self) -> ToolDefinition:
		return graph_tool(
			name="graph_get_relation",
			properties={"relation_id": {"type": "string", "description": "关系 ID"}},
			required=["relation_id"],
			execute=self._handlers["graph_get_relation"],
			policy=GraphToolPolicy(is_read_only=True, capability="graph_read", risk_level="safe"),
		)

	def _graph_list_entities_definition(self) -> ToolDefinition:
		return graph_tool(
			name="graph_list_entities",
			properties={
				"limit": {"type": "integer", "default": self._config.default_limit},
				"offset": {"type": "integer", "default": 0},
			},
			required=[],
			execute=self._handlers["graph_list_entities"],
			policy=GraphToolPolicy(is_read_only=True, capability="graph_read", risk_level="safe"),
		)

	def _graph_delete_entity_definition(self) -> ToolDefinition:
		return graph_tool(
			name="graph_delete_entity",
			properties={"entity_id": {"type": "string", "description": "实体 ID"}},
			required=["entity_id"],
			execute=self._handlers["graph_delete_entity"],
			policy=GraphToolPolicy(is_read_only=False, capability="graph_delete", risk_level="dangerous"),
		)

	def _graph_list_relations_definition(self) -> ToolDefinition:
		return graph_tool(
			name="graph_list_relations",
			properties={
				"entity_id": {"type": "string", "description": "可选实体 ID"},
				"limit": {"type": "integer", "default": self._config.default_limit},
				"offset": {"type": "integer", "default": 0},
			},
			required=[],
			execute=self._handlers["graph_list_relations"],
			policy=GraphToolPolicy(is_read_only=True, capability="graph_read", risk_level="safe"),
		)

	def _graph_delete_relation_definition(self) -> ToolDefinition:
		return graph_tool(
			name="graph_delete_relation",
			properties={"relation_id": {"type": "string", "description": "关系 ID"}},
			required=["relation_id"],
			execute=self._handlers["graph_delete_relation"],
			policy=GraphToolPolicy(is_read_only=False, capability="graph_delete", risk_level="dangerous"),
		)

	def _graph_status_definition(self) -> ToolDefinition:
		return graph_tool(
			name="graph_status",
			properties={},
			required=[],
			execute=self._handlers["graph_status"],
			policy=GraphToolPolicy(is_read_only=True, capability="graph_read", risk_level="safe"),
		)

	def _graph_reload_sources_definition(self) -> ToolDefinition:
		return graph_tool(
			name="graph_reload_sources",
			properties={"clear_existing": {"type": "boolean", "default": False}},
			required=[],
			execute=self._handlers["graph_reload_sources"],
			policy=GraphToolPolicy(is_read_only=False, capability="graph_write", risk_level="moderate"),
		)

	def _graph_export_definition(self) -> ToolDefinition:
		return graph_tool(
			name="graph_export",
			properties={},
			required=[],
			execute=self._handlers["graph_export"],
			policy=GraphToolPolicy(is_read_only=True, capability="graph_read", risk_level="safe"),
		)

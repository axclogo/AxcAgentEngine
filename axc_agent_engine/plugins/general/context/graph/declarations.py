"""graph public tool contracts. graph 公开工具契约。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"graph_search",
		"搜索知识图谱",
		"graph_read",
		"safe",
		description=(
			"Search the configured knowledge graph for matching entities and relations. Returns matching records."
		),
	),
	ToolDeclaration(
		"graph_upsert_entity",
		"更新图谱实体",
		"graph_write",
		"moderate",
		description=(
			"Create or update a graph entity using the supplied name, type, aliases and metadata. Returns the "
			"persisted entity."
		),
	),
	ToolDeclaration(
		"graph_upsert_relation",
		"更新图谱关系",
		"graph_write",
		"moderate",
		description="Create or update a relation between graph entities. Returns the persisted relation.",
	),
	ToolDeclaration(
		"graph_get_entity",
		"读取图谱实体",
		"graph_read",
		"safe",
		description="Read a graph entity by its identifier. Returns its stored fields and requested metadata.",
	),
	ToolDeclaration(
		"graph_get_relation",
		"读取图谱关系",
		"graph_read",
		"safe",
		description="Read a graph relation by its identifier. Returns its stored fields and requested metadata.",
	),
	ToolDeclaration(
		"graph_list_entities",
		"列出图谱实体",
		"graph_read",
		"safe",
		description="List graph entities matching the supplied filters and pagination limits.",
	),
	ToolDeclaration(
		"graph_delete_entity",
		"删除图谱实体",
		"graph_delete",
		"dangerous",
		description=(
			"Delete a graph entity by its identifier under the host permission policy. Returns the deletion outcome."
		),
	),
	ToolDeclaration(
		"graph_list_relations",
		"列出图谱关系",
		"graph_read",
		"safe",
		description="List graph relations matching the supplied filters and pagination limits.",
	),
	ToolDeclaration(
		"graph_delete_relation",
		"删除图谱关系",
		"graph_delete",
		"dangerous",
		description=(
			"Delete a graph relation by its identifier under the host permission policy. Returns the deletion outcome."
		),
	),
	ToolDeclaration(
		"graph_status",
		"查看图谱状态",
		"graph_read",
		"safe",
		description=(
			"Return graph configuration, available storage status and source information without modifying records."
		),
	),
	ToolDeclaration(
		"graph_reload_sources",
		"重新加载图谱数据源",
		"graph_write",
		"moderate",
		description=(
			"Reload configured graph sources into the graph store. Returns the reload outcome and source statistics."
		),
	),
	ToolDeclaration(
		"graph_export",
		"导出知识图谱",
		"graph_read",
		"safe",
		description="Export graph records in the requested supported representation. Returns the export payload.",
	),
)

CAPABILITY_DECLARATIONS = (
	CapabilityDeclaration("graph_delete", "dangerous"),
	CapabilityDeclaration("graph_read", "safe"),
	CapabilityDeclaration("graph_write", "moderate"),
)

TOOL_DISPLAY_NAMES = {tool.name: tool.display_name for tool in TOOL_DECLARATIONS}
TOOL_DESCRIPTIONS = {tool.name: tool.description for tool in TOOL_DECLARATIONS}

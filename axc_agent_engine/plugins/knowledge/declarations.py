"""knowledge public tool contracts. knowledge 公开工具契约。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"knowledge_search",
		"搜索知识库",
		"knowledge_read",
		"safe",
		description=(
			"Search the configured knowledge base for relevant passages. Returns retrieved content and source "
			"information."
		),
	),
)

CAPABILITY_DECLARATIONS = (CapabilityDeclaration("knowledge_read", "safe"),)

TOOL_DISPLAY_NAMES = {tool.name: tool.display_name for tool in TOOL_DECLARATIONS}
TOOL_DESCRIPTIONS = {tool.name: tool.description for tool in TOOL_DECLARATIONS}

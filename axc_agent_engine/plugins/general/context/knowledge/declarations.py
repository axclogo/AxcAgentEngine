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
	ToolDeclaration(
		"knowledge_read",
		"阅读知识原文",
		"knowledge_read",
		"safe",
		description=(
			"Read a document or section after knowledge_search. Copy document_id and doc_sha256 from its citation "
			"as document_id and expected_sha256. Use next_offset to continue reading with the same hash and section. "
			"A changed document raises an error; search again to obtain its current version."
		),
		condition="knowledge.index exposes async read_document",
	),
)

CAPABILITY_DECLARATIONS = (CapabilityDeclaration("knowledge_read", "safe"),)

TOOL_DISPLAY_NAMES = {tool.name: tool.display_name for tool in TOOL_DECLARATIONS}
TOOL_DESCRIPTIONS = {tool.name: tool.description for tool in TOOL_DECLARATIONS}

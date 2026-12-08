"""knowledge public tool contracts. knowledge 公开工具契约。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ResourceAvailability, ToolDeclaration

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"knowledge_search",
		"搜索知识库",
		"Search knowledge base",
		"knowledge_read",
		"safe",
		description="Search the configured knowledge base for relevant passages and source information.",
		parameters={
			"type": "object",
			"properties": {
				"query": {"type": "string", "description": "Search query"},
				"top_k": {"type": "integer", "description": "Maximum results", "default": 5, "minimum": 1},
				"candidate_k": {"type": "integer", "description": "Candidate count", "default": 30, "minimum": 1},
				"namespace": {"type": "string", "description": "Knowledge namespace"},
				"filters": {"type": "object", "description": "Metadata filters"},
				"allowed_acl_tags": {
					"type": "array",
					"items": {"type": "string"},
					"description": "Authorized ACL tags",
				},
				"min_score": {"type": "number", "description": "Explicit minimum score"},
				"include_trace": {"type": "boolean", "description": "Include retrieval trace", "default": False},
			},
			"required": ["query"],
		},
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"knowledge_read",
		"阅读知识原文",
		"Read knowledge document",
		"knowledge_read",
		"safe",
		description=(
			"Read a document or section after knowledge_search. Copy document_id and doc_sha256 from its citation "
			"as document_id and expected_sha256. Use next_offset to continue reading with the same hash and section. "
			"A changed document raises an error; search again to obtain its current version."
		),
		parameters={
			"type": "object",
			"properties": {
				"document_id": {"type": "string", "minLength": 1, "description": "Document ID from a search citation"},
				"expected_sha256": {"type": "string", "minLength": 1, "description": "Citation version hash"},
				"section": {"type": "string", "minLength": 1, "description": "Heading path joined with ' > '"},
				"offset": {"type": "integer", "minimum": 0, "default": 0, "description": "Character offset"},
				"max_chars": {"type": "integer", "minimum": 1, "maximum": 20000, "default": 20000},
			},
			"required": ["document_id", "expected_sha256"],
			"additionalProperties": False,
		},
		invocation="agent",
		availability=ResourceAvailability("knowledge.index", "read_document"),
	),
)

CAPABILITY_DECLARATIONS = (CapabilityDeclaration("knowledge_read", "safe"),)

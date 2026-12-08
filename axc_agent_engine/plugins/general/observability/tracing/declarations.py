"""tracing public tool contracts. tracing 公开工具契约。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"trace_status",
		"查看追踪状态",
		"Show tracing status",
		"trace_read",
		description="Return tracing plugin status, configuration and write statistics.",
		parameters={"type": "object", "properties": {}},
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"get_trace",
		"读取执行追踪",
		"Read execution trace",
		"trace_read",
		description="Read the recorded spans for a trace_id. Returns the span list.",
		parameters={
			"type": "object",
			"properties": {"trace_id": {"type": "string", "description": "Trace ID"}},
			"required": ["trace_id"],
		},
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"list_traces",
		"列出执行追踪",
		"List execution traces",
		"trace_read",
		description="List summaries of recently collected traces.",
		parameters={
			"type": "object",
			"properties": {
				"session_id": {"type": "string", "description": "Optional session ID", "default": ""},
				"limit": {"type": "integer", "description": "Maximum results", "default": 20},
			},
		},
		invocation="agent",
		availability=None,
	),
)

CAPABILITY_DECLARATIONS = (CapabilityDeclaration("trace_read", "safe"),)

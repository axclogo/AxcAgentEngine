"""tracing public tool contracts. tracing 公开工具契约。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"trace_status",
		"查看追踪状态",
		"trace_read",
		"safe",
		description="Return tracing plugin status, configuration and write statistics.",
	),
	ToolDeclaration(
		"get_trace",
		"读取执行追踪",
		"trace_read",
		"safe",
		description="Read the recorded spans for a trace_id. Returns the span list.",
	),
	ToolDeclaration(
		"list_traces",
		"列出执行追踪",
		"trace_read",
		"safe",
		description="List summaries of recently collected traces.",
	),
)

CAPABILITY_DECLARATIONS = (CapabilityDeclaration("trace_read", "safe"),)

TOOL_DISPLAY_NAMES = {tool.name: tool.display_name for tool in TOOL_DECLARATIONS}
TOOL_DESCRIPTIONS = {tool.name: tool.description for tool in TOOL_DECLARATIONS}

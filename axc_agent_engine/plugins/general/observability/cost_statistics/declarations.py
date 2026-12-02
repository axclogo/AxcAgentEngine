"""cost_statistics public tool contracts. cost_statistics 公开工具契约。"""

from axc_agent_engine.extensions.declarations import ToolDeclaration

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"cost_statistics",
		"查看用量统计",
		"",
		"safe",
		description=(
			"Return token usage statistics for the current execution. This read-only tool does not block "
			"execution, select a fallback model or charge fees."
		),
	),
)

CAPABILITY_DECLARATIONS = ()

TOOL_DISPLAY_NAMES = {tool.name: tool.display_name for tool in TOOL_DECLARATIONS}
TOOL_DESCRIPTIONS = {tool.name: tool.description for tool in TOOL_DECLARATIONS}

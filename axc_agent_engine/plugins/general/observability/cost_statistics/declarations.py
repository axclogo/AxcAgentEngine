"""cost_statistics public tool contracts. cost_statistics 公开工具契约。"""

from axc_agent_engine.extensions.declarations import ToolDeclaration

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"cost_statistics",
		"查看用量统计",
		"Show usage statistics",
		description=(
			"Return token usage statistics for the current execution. This read-only tool does not block "
			"execution, select a fallback model or charge fees."
		),
		parameters={"type": "object", "properties": {}},
		invocation="agent",
		availability=None,
	),
)

CAPABILITY_DECLARATIONS = ()

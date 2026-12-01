"""output_format public tool contracts. output_format 公开工具契约。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"output_format_validate",
		"校验输出格式",
		"output_validation",
		"safe",
		description=(
			"Validate a draft against the configured output format contract. Returns validation results; this "
			"does not establish independent business acceptance."
		),
	),
)

CAPABILITY_DECLARATIONS = (CapabilityDeclaration("output_validation", "safe"),)

TOOL_DISPLAY_NAMES = {tool.name: tool.display_name for tool in TOOL_DECLARATIONS}
TOOL_DESCRIPTIONS = {tool.name: tool.description for tool in TOOL_DECLARATIONS}

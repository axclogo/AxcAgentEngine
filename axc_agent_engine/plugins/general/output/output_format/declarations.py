"""output_format public tool contracts. output_format 公开工具契约。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"output_format_validate",
		"校验输出格式",
		"Validate output format",
		"output_validation",
		description=(
			"Validate a draft against the configured output format contract. Returns validation results; this "
			"does not establish independent business acceptance."
		),
		parameters={
			"type": "object",
			"properties": {
				"content": {"type": "string", "description": "Draft content to validate"},
				"repair": {"type": "boolean", "description": "Attempt repair", "default": False},
			},
			"required": ["content"],
		},
		invocation="agent",
		availability=None,
	),
)

CAPABILITY_DECLARATIONS = (CapabilityDeclaration("output_validation", "safe"),)

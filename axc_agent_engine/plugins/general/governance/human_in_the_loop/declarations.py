"""human_in_the_loop public tool contracts. human_in_the_loop 公开工具契约。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ConfigAvailability, ToolDeclaration

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"ask_human",
		"请求人工确认",
		"Ask a human",
		"human_approval",
		description=(
			"Ask the user a question with optional choices and wait for a reply through the host InteractionChannel. "
			"When self-check is enabled, the first call returns a one-time self_check_token; pass it on the next call. "
			"Returns the answer, or a durable skipped result with guidance when the reply times out."
		),
		parameters={
			"type": "object",
			"properties": {
				"question": {"type": "string", "description": "Question to ask"},
				"options": {"type": "array", "items": {"type": "string"}, "description": "Optional choices"},
				"self_check_token": {
					"type": "string",
					"description": "One-time token returned by the preceding self-check request in this run",
				},
			},
			"required": ["question"],
		},
		invocation="agent",
		availability=ConfigAvailability("ask_human", True),
	),
)

CAPABILITY_DECLARATIONS = (CapabilityDeclaration("human_approval", "safe"),)

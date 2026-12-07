"""human_in_the_loop public tool contracts. human_in_the_loop 公开工具契约。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"ask_human",
		"请求人工确认",
		"human_approval",
		"safe",
		condition="human_in_the_loop.enable_ask_human is true.",
		description=(
			"Ask the user a question with optional choices and wait for a reply through the host InteractionChannel. "
			"Returns the answer, or a durable skipped result with guidance when the reply times out."
		),
	),
)

CAPABILITY_DECLARATIONS = (CapabilityDeclaration("human_approval", "safe"),)

TOOL_DISPLAY_NAMES = {tool.name: tool.display_name for tool in TOOL_DECLARATIONS}
TOOL_DESCRIPTIONS = {tool.name: tool.description for tool in TOOL_DECLARATIONS}

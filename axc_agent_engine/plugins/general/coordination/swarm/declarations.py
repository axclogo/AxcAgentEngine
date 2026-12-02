"""swarm public tool contracts. swarm 公开工具契约。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"delegate_tasks",
		"分派多智能体任务",
		"agent_call",
		"moderate",
		description=(
			"Atomically submit a batch of child task contracts and their dependency graph, then wait for "
			"their outcomes. Original requirements and inherited constraints remain authoritative. Encode "
			"completion criteria in each output_schema and acceptance checks. Only persisted IDs or IDs in "
			"this batch may be dependencies. Returns authoritative task records; retain failures, unknown "
			"states and limitations, and use only accepted results as delivery evidence."
			' For artifact-valued output_schema use {"$ref":"#/$defs/ArtifactRef"} directly or in a property '
			"or items schema. The engine freezes the canonical definition in the contract; do not handwrite "
			"or override the reference structure."
		),
	),
)

CAPABILITY_DECLARATIONS = (CapabilityDeclaration("agent_call", "safe"),)

TOOL_DISPLAY_NAMES = {tool.name: tool.display_name for tool in TOOL_DECLARATIONS}
TOOL_DESCRIPTIONS = {tool.name: tool.description for tool in TOOL_DECLARATIONS}

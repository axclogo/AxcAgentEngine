"""swarm public tool contracts. swarm 公开工具契约。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.plugins.runtime.task_runtime.proposals import DelegationBatch

TOOL_DECLARATIONS = (
	ToolDeclaration(
		"delegate_tasks",
		"分派多智能体任务",
		"Delegate task batch",
		"agent_call",
		"moderate",
		description=(
			"Atomically submit a batch of child task contracts and their dependency graph, then wait for "
			"their outcomes. Original requirements and inherited constraints remain authoritative. Encode "
			"completion criteria in each output_schema and acceptance checks. Only persisted IDs or IDs in "
			"this batch may be dependencies. Returns authoritative task records; retain failures, unknown "
			"states and limitations, and use only accepted results as delivery evidence."
		),
		parameters=DelegationBatch.model_json_schema(),
		invocation="agent",
		availability=None,
	),
)

CAPABILITY_DECLARATIONS = (CapabilityDeclaration("agent_call", "safe"),)

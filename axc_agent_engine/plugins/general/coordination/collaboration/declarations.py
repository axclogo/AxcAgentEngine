"""collaboration public tool contracts. collaboration 公开工具契约。"""

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ConfigAvailability, ToolDeclaration
from axc_agent_engine.plugins.runtime.task_runtime.declarations import RECONCILIATION_DECLARATION
from axc_agent_engine.plugins.runtime.task_runtime.proposals import (
	ArtifactPublication,
	Delegation,
	TaskCancellation,
	TaskSelector,
	TaskWait,
)

TOOL_DECLARATIONS = (
	RECONCILIATION_DECLARATION,
	ToolDeclaration(
		"agent_list",
		"列出智能体",
		"List agents",
		"agent_call",
		"safe",
		description=(
			"List agents available for delegation and their host-provided descriptions. Use this to select a "
			"permitted delegate; listing an agent does not create or execute a task. Returns agent names and "
			"descriptions unchanged."
		),
		parameters={"type": "object", "properties": {}, "additionalProperties": False},
		invocation="agent",
		availability=ConfigAvailability("expose_agent_list", True),
	),
	ToolDeclaration(
		"delegate_task",
		"委派契约任务",
		"Delegate contract task",
		"agent_call",
		"moderate",
		description=(
			"Delegate part of the current parent task to another agent by submitting a child task contract. "
			"The child receives the original requirement text. Its objective is subordinate to those "
			"requirements and inherited constraints and cannot override them. Encode completion criteria in "
			"output_schema and acceptance checks, not only in objective. Inherited constraint IDs must not be "
			"repeated or overridden. Use only persisted dependency IDs, or IDs in the same atomic batch. "
			"Returns the authoritative task record; submission is not acceptance. Do not use the child result "
			"as a delivery basis until its status is accepted."
		),
		parameters=Delegation.model_json_schema(),
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"inspect_task",
		"查询契约任务",
		"Inspect contract task",
		"agent_call",
		"safe",
		description=(
			"Read the authoritative persisted record of an existing task in the current task subtree. Use "
			"this to inspect current status, candidate results and verification records without waiting. Do "
			"not query ancestors, siblings or tasks outside this subtree. Returns the actual task record; "
			"candidate claims do not establish acceptance."
		),
		parameters=TaskSelector.model_json_schema(),
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"wait_task",
		"等待契约任务",
		"Wait for contract task",
		"agent_call",
		"moderate",
		description=(
			"Wait for a persisted descendant task to reach a terminal state, or until timeout. Use after "
			"submitting work; do not wait on the current task, an ancestor, a sibling or a nonexistent task. "
			"Returns the authoritative task record, including status and verification records. A timeout may "
			"return a nonterminal state. candidate.output is a candidate claim, not authoritative status; use "
			"verifications for independent acceptance evidence."
		),
		parameters=TaskWait.model_json_schema(),
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"cancel_task",
		"取消契约任务",
		"Cancel contract task",
		"agent_call",
		"moderate",
		description=(
			"Request cancellation of a descendant task using its observed expected_version and a reason. Use "
			"when its remaining work is no longer needed; do not cancel ancestors, siblings or the current "
			"task. Returns the actual persisted state. A cancellation request is not proof of completed "
			"cancellation; inspect the returned status and reconciliation requirements."
		),
		parameters=TaskCancellation.model_json_schema(),
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"publish_task_artifact",
		"发布任务产物",
		"Publish task artifact",
		"agent_call",
		"moderate",
		description=(
			"Publish content produced by the current task attempt as an immutable artifact. Use after "
			"creating an artifact, not to invent a reference to an existing or unpublished resource. Returns "
			"the complete ArtifactRef with scope, identity, producer, hash, size and media type. Copy every "
			"returned field exactly when submitting or forwarding the artifact; never handwrite or guess IDs, "
			"hashes or producer identities. Publication alone does not establish task acceptance."
		),
		parameters=ArtifactPublication.model_json_schema(),
		invocation="agent",
		availability=None,
	),
)

CAPABILITY_DECLARATIONS = (
	CapabilityDeclaration("agent_call", "safe"),
	CapabilityDeclaration("task_reconcile", "moderate"),
)

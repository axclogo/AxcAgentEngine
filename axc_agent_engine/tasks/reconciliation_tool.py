"""Collaboration tool adapter and trusted approval payload. 协作核对工具适配与可信审批载荷。"""

import asyncio
from copy import deepcopy

from axc_agent_engine.core.context import ExecutionContext
from axc_agent_engine.core.schema import ToolDefinition
from axc_agent_engine.tasks.binding import TaskBinding, current_binding
from axc_agent_engine.tasks.contracts import ReconciliationApproval, ReconciliationProposal, TaskRecord, ToolObservation
from axc_agent_engine.tasks.errors import CorrectableTaskError
from axc_agent_engine.tasks.model_context import task_output
from axc_agent_engine.tasks.reconciliation import apply_reconciliation, approval_view, validate_reconciliation
from axc_agent_engine.tasks.schema import canonical_json
from axc_agent_engine.tools.tool_output import ToolOutput


def reconciliation_binding() -> TaskBinding:
	binding = current_binding()
	if binding is None:
		raise CorrectableTaskError("Reconciliation requires a current task attempt or root reconciliation run")
	return binding


async def validate_proposal(arguments: dict) -> tuple[TaskRecord, ReconciliationProposal, tuple[ToolObservation, ...]]:
	proposal = ReconciliationProposal.model_validate_json(canonical_json(arguments))
	binding = reconciliation_binding()
	target, observations = await binding.service.store.transact(
		binding.lease.scope_id,
		lambda tx: validate_reconciliation(tx, binding, proposal),
	)
	return target, proposal, observations


async def preflight(arguments: dict) -> None:
	await validate_proposal(arguments)


async def preview_reconciliation(ctx: ExecutionContext, arguments: dict) -> dict:
	from axc_agent_engine.tools.policy import evaluate_tool_policy

	metadata = ctx.runtime.plugin_states["_tool_runtime_contexts"][id(asyncio.current_task())]
	runtime = metadata["runtime"]
	if not (decision := evaluate_tool_policy(ctx, runtime)).allowed:
		raise CorrectableTaskError(decision.to_error().message)
	target, proposal, observations = await validate_proposal(arguments)
	runtime.approved_arguments = deepcopy(arguments)
	return approval_view(target, proposal, observations)


async def reconcile(arguments: dict, context: dict) -> ToolOutput:
	binding = reconciliation_binding()
	proposal = ReconciliationProposal.model_validate_json(canonical_json(arguments))
	approval = context["reconciliation_approval"]
	if not isinstance(approval, ReconciliationApproval):
		raise TypeError("Reconciliation requires trusted tool approval state")
	record = await binding.service.store.transact(
		binding.lease.scope_id,
		lambda tx: apply_reconciliation(tx, binding, proposal, approval),
	)
	return task_output(record)


def reconciliation_tool(*, root: bool = False) -> ToolDefinition:
	from axc_agent_engine.plugins.builtin.declarations import TOOL_DECLARATIONS

	declaration = next(item for item in TOOL_DECLARATIONS["collaboration"] if item.name == "reconcile_task")
	return ToolDefinition(
		name=declaration.name,
		display_name=declaration.display_name,
		description=declaration.description,
		parameters=ReconciliationProposal.model_json_schema(),
		capability=declaration.capability,
		risk_level=declaration.risk_level,
		is_read_only=False,
		tracks_effects=False,
		ends_run=root,
		execute=reconcile,
		validate_arguments=preflight,
		timeout=0,
	)

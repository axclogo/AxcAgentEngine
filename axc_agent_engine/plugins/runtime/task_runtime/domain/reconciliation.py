"""Evidence-bound model reconciliation, separate from host resolution. 基于证据的模型核对独立于宿主核对接口。"""

from typing import TYPE_CHECKING

from axc_agent_engine.plugins.runtime.task_runtime.domain.lifecycle import unsettled_descendant_ids
from axc_agent_engine.plugins.runtime.task_runtime.domain.ownership import replace_attempt
from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import check_requirements
from axc_agent_engine.plugins.runtime.task_runtime.domain.state import transition
from axc_agent_engine.plugins.runtime.task_runtime.errors import (
	CorrectableTaskError,
	TaskConflictError,
	TaskError,
	TaskErrorCode,
)
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	ReconciliationApproval,
	ReconciliationProposal,
	ReconciliationRecord,
	SettlementStatus,
	TaskRecord,
	TaskStatus,
	ToolObservation,
)
from axc_agent_engine.plugins.runtime.task_runtime.ports import TaskTransaction

if TYPE_CHECKING:
	from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import TaskBinding


def unknown_writes(record: TaskRecord) -> list[dict]:
	if record.status != TaskStatus.BLOCKED or not record.attempts:
		return []
	attempt = record.attempts[-1]
	if not attempt.reconciliation_required:
		return []
	return [
		{
			"effect_id": effect.effect_id,
			"tool_name": effect.tool_name,
			"arguments": effect.arguments,
			"started_at": effect.started_at,
			"partial_result": effect.partial_result,
		}
		for effect in attempt.effects
		if effect.status != "known"
	]


def blocked_version(tx: TaskTransaction, record: TaskRecord) -> int:
	version = record.state_version
	for event in reversed(tx.events(record.contract.task_id)):
		if event.status != TaskStatus.BLOCKED:
			break
		version = event.state_version
	return version


def root_authority(tx: TaskTransaction, binding: "TaskBinding") -> TaskRecord:
	record = tx.task(binding.lease.task_id)
	run = record.reconciliation_runs[-1] if record.reconciliation_runs else None
	if (
		run is None
		or run.run_id != binding.reconciliation_run_id
		or run.status != "running"
		or run.worker_id != binding.lease.worker_id
		or run.expires_at <= tx.now
		or record.contract.parent_task_id is not None
		or record.status != TaskStatus.BLOCKED
		or not record.attempts
		or record.attempts[-1].attempt_id != run.attempt_id
		or blocked_version(tx, record) != run.blocked_version
		or record.cancellation_requested
	):
		raise TaskConflictError(TaskErrorCode.OWNERSHIP_CONFLICT, "Reconciliation run is no longer authorized")
	return record


def check_target(tx: TaskTransaction, binding: "TaskBinding", proposal: ReconciliationProposal) -> TaskRecord:
	actor = binding.authority(tx)
	try:
		target = tx.task(proposal.task_id)
	except TaskError as exc:
		if exc.code == TaskErrorCode.MISSING_REFERENCE:
			raise CorrectableTaskError("Reconciliation target does not exist in this scope") from exc
		raise
	if binding.reconciliation_run_id:
		if target.contract.task_id != actor.contract.task_id:
			raise CorrectableTaskError("This reconciliation run may only reconcile its root task")
	else:
		check_descendant(tx, actor, target)
	if target.state_version != proposal.expected_version:
		raise CorrectableTaskError("Task version changed; inspect_task again and review the evidence")
	if target.status != TaskStatus.BLOCKED or not target.attempts or not target.attempts[-1].reconciliation_required:
		raise CorrectableTaskError("Target is not blocked awaiting reconciliation")
	if target.attempts[-1].reconciliation is not None:
		raise CorrectableTaskError("This attempt already has an immutable reconciliation")
	if pending := unsettled_descendant_ids(tx, proposal.task_id):
		raise CorrectableTaskError("Reconcile or finish descendants first: " + ", ".join(pending))
	return target


def check_descendant(tx: TaskTransaction, actor: TaskRecord, target: TaskRecord) -> None:
	if actor.contract.task_id == target.contract.task_id:
		raise CorrectableTaskError("An executing task cannot reconcile itself")
	current = target
	while current.contract.parent_task_id is not None:
		parent = tx.task(current.contract.parent_task_id)
		if not parent.attempts or parent.attempts[-1].attempt_id != current.contract.parent_attempt_id:
			raise CorrectableTaskError("Target belongs to an outdated ancestor attempt")
		if parent.contract.task_id == actor.contract.task_id:
			return
		current = parent
	raise CorrectableTaskError("Reconciliation is restricted to descendants, never ancestors or siblings")


def validate_reconciliation(
	tx: TaskTransaction, binding: "TaskBinding", proposal: ReconciliationProposal
) -> tuple[TaskRecord, tuple[ToolObservation, ...]]:
	target = check_target(tx, binding, proposal)
	observations = evidence_observations(tx, binding, target, proposal)
	ids = [effect.effect_id for effect in proposal.effects]
	if len(ids) != len(set(ids)) or set(ids) != {item["effect_id"] for item in unknown_writes(target)}:
		raise CorrectableTaskError("effects must cover every unknown write exactly once")
	if proposal.resolution == "safe_to_retry":
		if any(effect.observed != "not_applied" for effect in proposal.effects):
			raise CorrectableTaskError("safe_to_retry requires every effect to be not_applied")
		if any(effect.status == "known" for effect in target.attempts[-1].effects):
			raise CorrectableTaskError("Known writes cannot be discarded by safe_to_retry; use stop_with_known_effects")
		if target.cancellation_requested:
			raise CorrectableTaskError("Cancellation is pending; use stop_with_known_effects, never retry")
		if len(target.attempts) >= target.contract.policy.max_attempts:
			raise CorrectableTaskError("Attempt budget exhausted; only stop_with_known_effects is available")
		check_requirements(tx, target.contract)
	return target, observations


def evidence_observations(
	tx: TaskTransaction, binding: "TaskBinding", target: TaskRecord, proposal: ReconciliationProposal
) -> tuple[ToolObservation, ...]:
	binding.authority(tx)
	observations = tx.read_observations(
		binding.lease.task_id, binding.reconciliation_run_id or binding.lease.attempt_id
	)
	by_id = {item.tool_call_id: item for item in observations}
	ids = [item.tool_call_id for item in proposal.evidence]
	if len(ids) != len(set(ids)):
		raise CorrectableTaskError("Evidence tool_call_id values must be unique")
	version = blocked_version(tx, target)
	for ident in ids:
		item = by_id.get(ident)
		if item is None or item.success is not True or not item.is_read_only:
			raise CorrectableTaskError(f"Evidence {ident} must identify a successful read-only call in this attempt")
		if item.blocked_versions.get(proposal.task_id) != version:
			raise CorrectableTaskError(f"Evidence {ident} must be started after this task entered blocked")
	return tuple(by_id[ident] for ident in ids)


def apply_reconciliation(
	tx: TaskTransaction, binding: "TaskBinding", proposal: ReconciliationProposal, approval: ReconciliationApproval
) -> TaskRecord:
	target, observations = validate_reconciliation(tx, binding, proposal)
	receipt = ReconciliationRecord(
		**proposal.model_dump(),
		observations=observations,
		approval=approval,
		created_at=tx.now,
		reconciled_by_task_id=binding.lease.task_id,
		reconciled_by_attempt_id=binding.reconciliation_run_id or binding.lease.attempt_id,
	)
	attempt = target.attempts[-1].model_copy(
		update={
			"reconciliation": receipt,
			"settlement": SettlementStatus.KNOWN,
			"reconciliation_required": False,
		}
	)
	status = TaskStatus.READY if proposal.resolution == "safe_to_retry" else TaskStatus.FAILED
	if target.cancellation_requested:
		status = TaskStatus.CANCELLED
	updated = transition(replace_attempt(target, attempt), status, f"model_reconciled:{proposal.resolution}")
	if binding.reconciliation_run_id:
		run = updated.reconciliation_runs[-1].model_copy(update={"status": "completed"})
		updated = updated.model_copy(update={"reconciliation_runs": (*updated.reconciliation_runs[:-1], run)})
	tx.save_task(updated)
	return updated


def approval_view(
	target: TaskRecord, proposal: ReconciliationProposal, observations: tuple[ToolObservation, ...]
) -> dict:
	return {
		"task_id": target.contract.task_id,
		"objective": target.contract.objective,
		"unknown_writes": unknown_writes(target),
		**proposal.model_dump(mode="json", include={"resolution", "evidence", "effects"}),
		"observations": [
			item.model_dump(
				mode="json",
				include={
					"tool_call_id",
					"tool_name",
					"arguments",
					"summary",
				},
			)
			for item in observations
		],
	}

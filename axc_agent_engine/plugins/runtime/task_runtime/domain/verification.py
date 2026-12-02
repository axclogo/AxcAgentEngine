"""Acceptance records bind checks to exact candidate content. 验收记录绑定规则和确定候选内容。"""

from axc_agent_engine.plugins.runtime.task_runtime.domain.ownership import check_ancestors, owned_task, replace_attempt
from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import check_requirements
from axc_agent_engine.plugins.runtime.task_runtime.domain.state import transition
from axc_agent_engine.plugins.runtime.task_runtime.errors import InvalidTaskError, TaskConflictError, TaskErrorCode
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	SettlementStatus,
	TaskLease,
	TaskRecord,
	TaskResult,
	TaskStatus,
	VerificationRecord,
)
from axc_agent_engine.plugins.runtime.task_runtime.ports import TaskTransaction
from axc_agent_engine.plugins.runtime.task_runtime.verification import result_hash


def begin_verification(tx: TaskTransaction, lease: TaskLease) -> TaskRecord:
	record = owned_task(tx, lease)
	check_ancestors(tx, record.contract)
	check_requirements(tx, record.contract)
	updated = transition(record, TaskStatus.VERIFYING, "verification_started")
	tx.save_task(updated)
	return updated


def finish_verification(tx: TaskTransaction, lease: TaskLease, checks: tuple[VerificationRecord, ...]) -> TaskRecord:
	from axc_agent_engine.plugins.runtime.task_runtime.domain.lifecycle import cancel_children, unsettled_descendants

	record = owned_task(tx, lease)
	check_ancestors(tx, record.contract)
	check_requirements(tx, record.contract)
	if record.status != TaskStatus.VERIFYING:
		raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "Task is not being verified")
	result = record.attempts[-1].result
	if result is None:
		raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "No candidate result to verify")
	_validate_checks(record, checks, result)
	passed = all(check.passed for check in checks) and not result.unfulfilled_requirements
	if passed:
		_require_children(tx, record)
		status = TaskStatus.ACCEPTED
	else:
		cancel_children(tx, lease.task_id)
		status = TaskStatus.READY if len(record.attempts) < record.contract.policy.max_attempts else TaskStatus.FAILED
		if _uncontained_effects(record) or unsettled_descendants(tx, lease.task_id):
			status = TaskStatus.BLOCKED
	attempt = record.attempts[-1].model_copy(
		update={"verifications": checks, "reconciliation_required": status == TaskStatus.BLOCKED}
	)
	if status == TaskStatus.BLOCKED and unsettled_descendants(tx, lease.task_id):
		attempt = attempt.model_copy(update={"settlement": SettlementStatus.UNKNOWN})
	reason = "verified" if passed else "verification_rejected"
	if status == TaskStatus.BLOCKED:
		reason = "verification_rejected_with_effects"
	updated = transition(replace_attempt(record, attempt), status, reason)
	tx.save_task(updated)
	return updated


def _uncontained_effects(record: TaskRecord) -> bool:
	attempt = record.attempts[-1]
	if not attempt.effects:
		return False
	assert attempt.result is not None
	workspace = attempt.workspace
	if workspace is None or workspace.patch is None or workspace.patch not in attempt.result.artifacts:
		return True
	return any(effect.status != "known" or effect.boundary != "workspace" for effect in attempt.effects)


def _validate_checks(record: TaskRecord, checks: tuple[VerificationRecord, ...], result: TaskResult) -> None:
	expected = {check.check_id: check for check in record.contract.checks}
	if len(checks) != len(expected) or {check.check_id for check in checks} != set(expected):
		raise InvalidTaskError(
			TaskErrorCode.INVALID_CONTRACT, "Verification must cover every required check exactly once"
		)
	for check in checks:
		if check.verifier_id != expected[check.check_id].verifier_id:
			raise InvalidTaskError(TaskErrorCode.FORBIDDEN, "Wrong verifier for acceptance check")
		if check.result_hash != result_hash(result) or check.contract_hash != record.contract.digest:
			raise TaskConflictError(TaskErrorCode.REVISION_CONFLICT, "Evidence refers to different result or contract")
		if any(ref.scope_id != record.contract.scope_id for ref in check.evidence):
			raise InvalidTaskError(TaskErrorCode.FORBIDDEN, "Evidence belongs to another scope")


def _require_children(tx: TaskTransaction, record: TaskRecord) -> None:
	from axc_agent_engine.plugins.runtime.task_runtime.domain.submissions import require_children

	require_children(tx, record)

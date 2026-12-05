"""Atomic, bounded candidate submissions and explicit branch dispositions. 原子限次提交与显式分支处置。"""

from pydantic import Field

from axc_agent_engine.plugins.runtime.task_runtime.domain.ownership import executing_task, replace_attempt
from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import check_requirements
from axc_agent_engine.plugins.runtime.task_runtime.errors import (
	CorrectableTaskError,
	InvalidTaskError,
	TaskConflictError,
	TaskError,
	TaskErrorCode,
	TaskHostActionRequiredError,
)
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	BranchReplacement,
	Identifier,
	NonemptyText,
	ProtocolRecord,
	TaskLease,
	TaskRecord,
	TaskResult,
	TaskStatus,
)
from axc_agent_engine.plugins.runtime.task_runtime.ports import TaskTransaction
from axc_agent_engine.plugins.runtime.task_runtime.schema import content_hash


class ReplacementProposal(ProtocolRecord):
	failed_task_id: Identifier
	replacement_task_id: Identifier
	reason: NonemptyText = Field(description="Explain why the accepted child replaces the failed or cancelled child.")


def count_submission(tx: TaskTransaction, lease: TaskLease) -> int:
	record = executing_task(tx, lease)
	attempt = record.attempts[-1]
	if attempt.proposed_result is not None:
		raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "A result has already been submitted")
	if attempt.result_submissions >= record.contract.policy.max_result_submissions:
		raise TaskConflictError(TaskErrorCode.SUBMISSION_LIMIT, "Result submission retry limit exceeded")
	attempt = attempt.model_copy(update={"result_submissions": attempt.result_submissions + 1})
	tx.save_task(replace_attempt(record, attempt).model_copy(update={"state_version": record.state_version + 1}))
	return attempt.result_submissions


def stage_result(tx: TaskTransaction, lease: TaskLease, result: TaskResult) -> None:
	from axc_agent_engine.plugins.runtime.task_runtime.domain.service import validate_result

	record = executing_task(tx, lease)
	if record.attempts[-1].proposed_result is not None:
		raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "A result has already been submitted")
	if not 0 < record.attempts[-1].result_submissions <= record.contract.policy.max_result_submissions:
		raise TaskConflictError(TaskErrorCode.SUBMISSION_LIMIT, "Result submission retry limit exceeded")
	try:
		validate_result(tx, lease, result)
	except TaskError as exc:
		if exc.code == TaskErrorCode.INVALID_CONTRACT:
			raise CorrectableTaskError(str(exc)) from exc
		raise
	try:
		require_children(tx, record)
	except TaskError as exc:
		if exc.code == TaskErrorCode.INVALID_TRANSITION:
			raise CorrectableTaskError(str(exc)) from exc
		raise
	attempt = record.attempts[-1].model_copy(update={"proposed_result": result})
	tx.save_task(replace_attempt(record, attempt).model_copy(update={"state_version": record.state_version + 1}))


def replacement_record(tx: TaskTransaction, parent: TaskRecord, proposal: ReplacementProposal) -> BranchReplacement:
	failed, replacement = tx.task(proposal.failed_task_id), tx.task(proposal.replacement_task_id)
	for child in (failed, replacement):
		if (child.contract.parent_task_id, child.contract.parent_attempt_id) != (
			parent.contract.task_id,
			parent.attempts[-1].attempt_id,
		):
			raise InvalidTaskError(
				TaskErrorCode.FORBIDDEN, "Replacement requires children of the current parent attempt"
			)
		check_requirements(tx, child.contract)
	if failed.status not in {TaskStatus.FAILED, TaskStatus.CANCELLED}:
		raise CorrectableTaskError(
			"Replaced child must be failed or cancelled; blocked writes require evidence-based "
			"reconcile_task or host reconciliation"
		)
	if failed.attempts and (
		failed.attempts[-1].settlement != "known"
		or failed.attempts[-1].reconciliation_required
		or any(effect.status != "known" for effect in failed.attempts[-1].effects)
	):
		raise TaskHostActionRequiredError(
			TaskErrorCode.OUTCOME_UNKNOWN, "Failed child still requires host reconciliation"
		)
	if replacement.status != TaskStatus.ACCEPTED:
		raise CorrectableTaskError("Replacement child must be independently accepted; call wait_task first")
	if not set(failed.contract.requirements) <= set(replacement.contract.requirements):
		raise CorrectableTaskError("Replacement must cover every requirement and revision of the failed child")
	attempt = replacement.attempts[-1]
	assert attempt.result is not None
	return BranchReplacement(
		failed_task_id=failed.contract.task_id,
		replacement_task_id=replacement.contract.task_id,
		reason=proposal.reason,
		failed_attempt_id=failed.attempts[-1].attempt_id if failed.attempts else None,
		replacement_attempt_id=attempt.attempt_id,
		replacement_result_hash=content_hash(attempt.result.model_dump(mode="json")),
		requirements=failed.contract.requirements,
		created_at=tx.now,
	)


def replace_branch(tx: TaskTransaction, lease: TaskLease, proposal: ReplacementProposal) -> BranchReplacement:
	parent = executing_task(tx, lease)
	if parent.attempts[-1].proposed_result is not None:
		raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "Result already submitted")
	new = replacement_record(tx, parent, proposal)
	previous = parent.attempts[-1].branch_replacements
	for item in previous:
		if item.failed_task_id == new.failed_task_id:
			if item.model_dump(exclude={"created_at"}) != new.model_dump(exclude={"created_at"}):
				raise CorrectableTaskError("Branch disposition is immutable")
			return item
	attempt = parent.attempts[-1].model_copy(update={"branch_replacements": (*previous, new)})
	tx.save_task(replace_attempt(parent, attempt).model_copy(update={"state_version": parent.state_version + 1}))
	return new


def require_children(tx: TaskTransaction, record: TaskRecord) -> None:
	disposed = set()
	for item in record.attempts[-1].branch_replacements:
		proposal = ReplacementProposal(
			failed_task_id=item.failed_task_id,
			replacement_task_id=item.replacement_task_id,
			reason=item.reason,
		)
		current = replacement_record(tx, record, proposal)
		if current.model_dump(exclude={"created_at"}) != item.model_dump(exclude={"created_at"}):
			raise TaskConflictError(TaskErrorCode.REVISION_CONFLICT, "Branch disposition evidence has changed")
		disposed.add(item.failed_task_id)
	pending = []
	for child in tx.tasks():
		dependency = child.contract.task_id in record.contract.dependencies
		direct = (child.contract.parent_task_id, child.contract.parent_attempt_id) == (
			record.contract.task_id,
			record.attempts[-1].attempt_id,
		)
		if not dependency and (not direct or child.contract.task_id in disposed):
			continue
		check_requirements(tx, child.contract)
		if child.status != TaskStatus.ACCEPTED:
			pending.append(f"{child.contract.task_id} ({child.status.value})")
	if pending:
		raise TaskConflictError(
			TaskErrorCode.INVALID_TRANSITION,
			"Required child or dependency is not accepted: " + ", ".join(pending) + ". "
			"Use wait_task for active children. For failed/cancelled children, delegate a replacement, wait for "
			"acceptance, then call replace_failed_task. For blocked unknown writes, use read-only tools and "
			"reconcile_task before replacing the branch.",
		)

"""Persist workspace evidence and reserve host cleanup. 持久记录工作区证据并预约宿主回收。"""

from axc_agent_engine.plugins.runtime.task_runtime.domain.ownership import executing_task
from axc_agent_engine.plugins.runtime.task_runtime.errors import (
	InvalidTaskError,
	TaskConflictError,
	TaskErrorCode,
	TaskHostActionRequiredError,
	TaskNotFoundError,
)
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	ArtifactRef,
	AttemptRecord,
	AttemptStatus,
	SettlementStatus,
	TaskLease,
	TaskRecord,
	TaskStatus,
	WorkspaceRecord,
)
from axc_agent_engine.plugins.runtime.task_runtime.ports import TaskTransaction, WorkspaceHandle

_ACTIVE = {TaskStatus.RUNNING, TaskStatus.SUBMITTED, TaskStatus.VERIFYING, TaskStatus.CANCEL_REQUESTED}


def attach_patch(tx: TaskTransaction, lease: TaskLease, ref: ArtifactRef) -> None:
	record = executing_task(tx, lease)
	attempt = record.attempts[-1]
	workspace = attempt.workspace
	if workspace is None or workspace.patch is not None:
		raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "Workspace patch is missing or already recorded")
	if (ref.scope_id, ref.producer_task_id, ref.producer_attempt_id, ref.media_type) != (
		lease.scope_id,
		lease.task_id,
		lease.attempt_id,
		"text/x-diff",
	):
		raise InvalidTaskError(TaskErrorCode.ARTIFACT_MISMATCH, "Workspace patch belongs to another attempt")
	_save_workspace(tx, record, attempt, workspace.model_copy(update={"patch": ref}))


def reserve_release(tx: TaskTransaction, task_id: str, attempt_id: str) -> WorkspaceHandle:
	record = tx.task(task_id)
	attempt = _attempt(record, attempt_id)
	workspace = attempt.workspace
	if workspace is None:
		raise TaskNotFoundError(TaskErrorCode.MISSING_REFERENCE, "Attempt has no workspace")
	if attempt.status == AttemptStatus.RUNNING or (attempt == record.attempts[-1] and record.status in _ACTIVE):
		raise TaskConflictError(
			TaskErrorCode.INVALID_TRANSITION, "Cannot release a workspace while its attempt is executing"
		)
	if any(run.attempt_id == attempt_id and run.status == "running" for run in record.reconciliation_runs):
		raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "Cannot release a workspace during reconciliation")
	if attempt.reconciliation_required or attempt.settlement != SettlementStatus.KNOWN:
		raise TaskHostActionRequiredError(
			TaskErrorCode.OUTCOME_UNKNOWN, "Cannot release a workspace with unreconciled effects"
		)
	if workspace.release_status != "available":
		raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, f"Workspace release is {workspace.release_status}")
	lease = TaskLease(
		scope_id=record.contract.scope_id,
		task_id=task_id,
		attempt_id=attempt_id,
		worker_id=attempt.worker_id,
		fence=attempt.fence,
	)
	handle = WorkspaceHandle(
		workspace.root,
		workspace.base_revision,
		lease,
		allowed_paths=workspace.allowed_paths,
		contains_effects=workspace.contains_effects,
	)
	_save_workspace(tx, record, attempt, workspace.model_copy(update={"release_status": "releasing"}))
	return handle


def finish_release(tx: TaskTransaction, handle: WorkspaceHandle) -> WorkspaceRecord:
	record = tx.task(handle.lease.task_id)
	attempt = _attempt(record, handle.lease.attempt_id)
	workspace = attempt.workspace
	if workspace is None or workspace.release_status != "releasing":
		raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "Workspace release was not reserved")
	updated = workspace.model_copy(update={"release_status": "released"})
	_save_workspace(tx, record, attempt, updated)
	return updated


def _attempt(record: TaskRecord, attempt_id: str) -> AttemptRecord:
	for attempt in record.attempts:
		if attempt.attempt_id == attempt_id:
			return attempt
	raise TaskNotFoundError(TaskErrorCode.MISSING_REFERENCE, f"Task has no attempt: {attempt_id}")


def _save_workspace(
	tx: TaskTransaction, record: TaskRecord, attempt: AttemptRecord, workspace: WorkspaceRecord
) -> None:
	updated = attempt.model_copy(update={"workspace": workspace})
	attempts = tuple(updated if item.attempt_id == attempt.attempt_id else item for item in record.attempts)
	tx.save_task(record.model_copy(update={"attempts": attempts, "state_version": record.state_version + 1}))

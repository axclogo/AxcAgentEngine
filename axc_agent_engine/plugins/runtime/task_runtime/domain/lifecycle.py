"""Cancellation and interrupted-write reconciliation. 取消与中断写入的结算。"""

from axc_agent_engine.plugins.runtime.task_runtime.domain.ownership import owned_attempt, owned_task, replace_attempt
from axc_agent_engine.plugins.runtime.task_runtime.domain.state import TERMINAL_STATUSES, transition
from axc_agent_engine.plugins.runtime.task_runtime.errors import (
	InvalidTaskError,
	TaskConflictError,
	TaskErrorCode,
	TaskHostActionRequiredError,
)
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	AttemptStatus,
	SettlementStatus,
	TaskLease,
	TaskRecord,
	TaskStatus,
)
from axc_agent_engine.plugins.runtime.task_runtime.ports import TaskTransaction


def cancel_task(tx: TaskTransaction, task_id: str, expected_version: int | None, reason: str) -> TaskRecord:
	record = tx.task(task_id)
	if expected_version is None and (record.status in TERMINAL_STATUSES or record.cancellation_requested):
		return record
	if expected_version is not None and (type(expected_version) is not int or record.state_version != expected_version):
		raise TaskConflictError(TaskErrorCode.REVISION_CONFLICT, "Task changed before cancellation")
	if record.status in TERMINAL_STATUSES:
		raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "Cannot cancel a terminal task")
	if record.status == TaskStatus.CANCEL_REQUESTED:
		return record
	active = record.status in {TaskStatus.RUNNING, TaskStatus.SUBMITTED, TaskStatus.VERIFYING}
	unsettled = record.attempts and record.attempts[-1].reconciliation_required
	if unsettled and record.status == TaskStatus.BLOCKED:
		updated = record.model_copy(update={"state_version": record.state_version + 1, "reason": reason})
	else:
		updated = transition(record, TaskStatus.CANCEL_REQUESTED if active else TaskStatus.CANCELLED, reason)
	updated = updated.model_copy(update={"cancellation_requested": True})
	tx.save_task(updated)
	cancel_children(tx, task_id)
	return updated


def cancel_children(tx: TaskTransaction, task_id: str) -> None:
	for child in tx.tasks():
		if child.contract.parent_task_id == task_id and child.status not in TERMINAL_STATUSES:
			cancel_task(tx, child.contract.task_id, child.state_version, f"parent_cancelled:{task_id}")


def cancel_owned(tx: TaskTransaction, lease: TaskLease, reason: str, settlement: SettlementStatus) -> TaskRecord:
	"""Cancel and settle the current owned attempt atomically. 在同一事务内核对、取消并结算当前尝试。"""
	record = tx.task(lease.task_id)
	owned_attempt(record, lease)
	if record.status in TERMINAL_STATUSES or record.status == TaskStatus.BLOCKED:
		return record
	owned_task(tx, lease)
	updated = cancel_task(tx, lease.task_id, record.state_version, reason)
	if record.status == TaskStatus.READY:
		return updated
	error = "cancelled_with_unconfirmed_effects" if settlement == SettlementStatus.UNKNOWN else reason
	return settle_attempt(tx, lease, error, settlement)


def unsettled_descendant_ids(tx: TaskTransaction, task_id: str) -> list[str]:
	ids = {task_id}
	records = tx.tasks()
	while True:
		expanded = ids | {item.contract.task_id for item in records if item.contract.parent_task_id in ids}
		if expanded == ids:
			return sorted(
				item.contract.task_id
				for item in records
				if item.contract.task_id in ids - {task_id} and item.status not in TERMINAL_STATUSES
			)
		ids = expanded


def unsettled_descendants(tx: TaskTransaction, task_id: str) -> bool:
	return bool(unsettled_descendant_ids(tx, task_id))


def settle_attempt(tx: TaskTransaction, lease: TaskLease, error: str, settlement: SettlementStatus) -> TaskRecord:
	record = owned_task(tx, lease)
	if record.status not in {
		TaskStatus.RUNNING,
		TaskStatus.SUBMITTED,
		TaskStatus.VERIFYING,
		TaskStatus.CANCEL_REQUESTED,
	}:
		raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "Attempt is no longer executing")
	cancel_children(tx, lease.task_id)
	if unsettled_descendants(tx, lease.task_id):
		settlement = SettlementStatus.UNKNOWN
	status = TaskStatus.CANCELLED if record.cancellation_requested else TaskStatus.FAILED
	if settlement == SettlementStatus.UNKNOWN:
		status = TaskStatus.BLOCKED
	attempt_status = AttemptStatus.CANCELLED if record.cancellation_requested else AttemptStatus.FAILED
	attempt = record.attempts[-1].model_copy(
		update={
			"status": attempt_status,
			"settlement": settlement,
			"error": error,
			"reconciliation_required": settlement == SettlementStatus.UNKNOWN,
		}
	)
	updated = transition(replace_attempt(record, attempt), status, error)
	tx.save_task(updated)
	return updated


def recover_expired(tx: TaskTransaction) -> list[TaskRecord]:
	results = []
	for item in _active_tasks(tx):
		record = tx.task(item.contract.task_id)
		if record.status not in {
			TaskStatus.RUNNING,
			TaskStatus.SUBMITTED,
			TaskStatus.VERIFYING,
			TaskStatus.CANCEL_REQUESTED,
		}:
			continue
		if record.attempts[-1].lease_until > tx.now:
			continue
		attempt = record.attempts[-1].model_copy(
			update={
				"status": AttemptStatus.INTERRUPTED,
				"settlement": SettlementStatus.UNKNOWN,
				"reconciliation_required": True,
				"error": "execution_lease_expired",
			}
		)
		updated = transition(replace_attempt(record, attempt), TaskStatus.BLOCKED, "outcome_unknown")
		tx.save_task(updated)
		cancel_children(tx, record.contract.task_id)
		results.append(updated)
	return results


def reconcile_task(tx: TaskTransaction, task_id: str, expected_version: int, resolution: str) -> TaskRecord:
	"""Explicit host resolution, independent of model reconciliation. 显式宿主核对接口，独立于模型核对。"""
	from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import check_requirements

	record = tx.task(task_id)
	if type(expected_version) is not int or record.state_version != expected_version:
		raise TaskConflictError(TaskErrorCode.REVISION_CONFLICT, "Task changed before reconciliation")
	if record.status != TaskStatus.BLOCKED or not record.attempts:
		raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "Task is not awaiting outcome reconciliation")
	if not record.attempts[-1].reconciliation_required:
		raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "Task has no unknown effects")
	if resolution not in {"safe_to_retry", "stop_with_known_effects"}:
		raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Unknown reconciliation resolution")
	if unsettled_descendants(tx, task_id):
		raise TaskHostActionRequiredError(
			TaskErrorCode.OUTCOME_UNKNOWN, "Reconcile unfinished descendants before their parent"
		)
	if record.cancellation_requested:
		status = TaskStatus.CANCELLED
	elif resolution == "safe_to_retry":
		check_requirements(tx, record.contract)
		if len(record.attempts) >= record.contract.policy.max_attempts:
			raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "Attempt budget exhausted")
		status = TaskStatus.READY
	else:
		status = TaskStatus.FAILED
	attempt = record.attempts[-1].model_copy(
		update={"settlement": SettlementStatus.KNOWN, "reconciliation_required": False}
	)
	updated = transition(replace_attempt(record, attempt), status, f"host_reconciled:{resolution}")
	tx.save_task(updated)
	return updated


def _active_tasks(tx: TaskTransaction):
	"""Recover active pages independently of retained terminal history. 恢复活动分页，不扫描保留的终态历史。"""
	after = ""
	statuses = ("running", "submitted", "verifying", "cancel_requested")
	while page := tx.select_tasks(statuses, after):
		yield from page
		after = page[-1].contract.task_id

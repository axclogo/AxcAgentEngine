"""Leases fence submissions without inventing external rollback. 租约隔离提交，不伪造外部回滚。"""

from axc_agent_engine.extensions.errors import ExecutionCancelledError
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskConflictError, TaskErrorCode
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	AttemptRecord,
	TaskContract,
	TaskLease,
	TaskRecord,
	TaskStatus,
)
from axc_agent_engine.plugins.runtime.task_runtime.ports import TaskTransaction


def owned_task(tx: TaskTransaction, lease: TaskLease) -> TaskRecord:
	record = tx.task(lease.task_id)
	attempt = owned_attempt(record, lease)
	if attempt.lease_until <= tx.now:
		raise TaskConflictError(TaskErrorCode.OWNERSHIP_CONFLICT, "Execution lease is stale or expired")
	return record


def owned_attempt(record: TaskRecord, lease: TaskLease) -> AttemptRecord:
	"""Check identity independently of whether execution remains active. 核对尝试身份，不预设仍在执行。"""
	if record.contract.scope_id != lease.scope_id or not record.attempts:
		raise TaskConflictError(TaskErrorCode.OWNERSHIP_CONFLICT, "Task has no matching execution owner")
	attempt = record.attempts[-1]
	identity = (attempt.attempt_id, attempt.worker_id, attempt.fence)
	if identity != (lease.attempt_id, lease.worker_id, lease.fence):
		raise TaskConflictError(TaskErrorCode.OWNERSHIP_CONFLICT, "Execution lease is stale or expired")
	return attempt


def replace_attempt(record: TaskRecord, attempt: AttemptRecord) -> TaskRecord:
	return record.model_copy(update={"attempts": (*record.attempts[:-1], attempt)})


def check_ancestors(tx: TaskTransaction, contract: TaskContract) -> None:
	"""Delegation authority expires with every ancestor attempt. 委派权限随任何祖先尝试失效。"""
	from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import check_requirements

	while contract.parent_task_id is not None:
		parent = tx.task(contract.parent_task_id)
		if not parent.attempts or parent.attempts[-1].attempt_id != contract.parent_attempt_id:
			raise TaskConflictError(
				TaskErrorCode.OWNERSHIP_CONFLICT, "Delegation belongs to an outdated parent attempt"
			)
		if parent.attempts[-1].lease_until <= tx.now:
			raise TaskConflictError(TaskErrorCode.OWNERSHIP_CONFLICT, "Ancestor execution lease has expired")
		if parent.status != TaskStatus.RUNNING or parent.cancellation_requested:
			raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "Delegation requires a running parent")
		check_requirements(tx, parent.contract)
		contract = parent.contract


def executing_task(tx: TaskTransaction, lease: TaskLease) -> TaskRecord:
	from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import check_requirements

	record = owned_task(tx, lease)
	if record.cancellation_requested:
		raise ExecutionCancelledError(record.reason)
	if record.status != TaskStatus.RUNNING:
		raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "Task no longer permits model or tool execution")
	check_requirements(tx, record.contract)
	check_ancestors(tx, record.contract)
	return record


def lease_for(record: TaskRecord) -> TaskLease:
	attempt = record.attempts[-1]
	return TaskLease(
		scope_id=record.contract.scope_id,
		task_id=record.contract.task_id,
		attempt_id=attempt.attempt_id,
		worker_id=attempt.worker_id,
		fence=attempt.fence,
	)

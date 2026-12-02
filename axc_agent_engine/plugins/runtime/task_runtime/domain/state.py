"""One checked lifecycle for all engineering tasks. 所有工程任务共用受检查的生命周期。"""

from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskConflictError, TaskErrorCode
from axc_agent_engine.plugins.runtime.task_runtime.models import TaskRecord, TaskStatus

TERMINAL_STATUSES = frozenset({TaskStatus.ACCEPTED, TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.SUPERSEDED})
_TRANSITIONS = {
	TaskStatus.DRAFT: {TaskStatus.READY, TaskStatus.BLOCKED, TaskStatus.SUPERSEDED, TaskStatus.CANCELLED},
	TaskStatus.READY: {TaskStatus.RUNNING, TaskStatus.BLOCKED, TaskStatus.SUPERSEDED, TaskStatus.CANCELLED},
	TaskStatus.RUNNING: {TaskStatus.SUBMITTED, TaskStatus.FAILED, TaskStatus.BLOCKED, TaskStatus.CANCEL_REQUESTED},
	TaskStatus.SUBMITTED: {
		TaskStatus.CANCEL_REQUESTED,
		TaskStatus.VERIFYING,
		TaskStatus.BLOCKED,
		TaskStatus.FAILED,
		TaskStatus.CANCELLED,
		TaskStatus.SUPERSEDED,
	},
	TaskStatus.VERIFYING: {
		TaskStatus.ACCEPTED,
		TaskStatus.READY,
		TaskStatus.FAILED,
		TaskStatus.BLOCKED,
		TaskStatus.CANCEL_REQUESTED,
	},
	TaskStatus.BLOCKED: {TaskStatus.READY, TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.SUPERSEDED},
	TaskStatus.CANCEL_REQUESTED: {TaskStatus.CANCELLED, TaskStatus.BLOCKED},
}


def transition(record: TaskRecord, status: TaskStatus, reason: str) -> TaskRecord:
	if status not in _TRANSITIONS.get(record.status, set()):
		raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, f"Illegal transition: {record.status} -> {status}")
	return record.model_copy(update={"status": status, "reason": reason, "state_version": record.state_version + 1})

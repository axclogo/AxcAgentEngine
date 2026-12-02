"""Typed task failures with explicit retry semantics. 具有明确重试语义的任务错误。"""

from enum import StrEnum

from axc_agent_engine.extensions.errors import (
	ExecutionError,
	ExecutionTimeoutError,
	HostActionRequiredError,
	InvalidArgumentError,
	NotFoundError,
	StateConflictError,
)
from axc_agent_engine.extensions.execution_hooks import CorrectableToolError, ExecutionAuthorityError


class TaskErrorCode(StrEnum):
	INVALID_CONTRACT = "invalid_contract"
	NO_RESULT = "no_result_submitted"
	SUBMISSION_LIMIT = "result_submission_limit"
	MISSING_REFERENCE = "missing_reference"
	REVISION_CONFLICT = "revision_conflict"
	OWNERSHIP_CONFLICT = "ownership_conflict"
	INVALID_TRANSITION = "invalid_transition"
	DEPENDENCY_CYCLE = "dependency_cycle"
	IDEMPOTENCY_CONFLICT = "idempotency_conflict"
	REQUIRED_INPUT_OVERFLOW = "required_input_overflow"
	VERIFICATION_REJECTED = "verification_rejected"
	OUTCOME_UNKNOWN = "outcome_unknown"
	ARTIFACT_MISMATCH = "artifact_mismatch"
	FORBIDDEN = "forbidden"
	WAIT_TIMEOUT = "wait_timeout"


class TaskError(ExecutionAuthorityError):
	"""Domain failures must not silently become successful results. 领域错误不得静默转成成功结果。"""

	def __init__(self, code: TaskErrorCode, message: str) -> None:
		super().__init__(message)
		self.code = code
		self.retryable = False


class InvalidTaskError(TaskError, InvalidArgumentError):
	"""Task input violates its public contract. 任务输入违反公开契约。"""


class TaskNotFoundError(TaskError, NotFoundError):
	"""A named task resource does not exist. 指定任务资源不存在。"""


class TaskConflictError(TaskError, StateConflictError):
	"""Task state or version conflicts with the requested action. 任务状态或版本与操作冲突。"""


class TaskHostActionRequiredError(TaskError, HostActionRequiredError):
	"""Independent host action is required before execution may continue. 继续执行前需要宿主独立处理。"""


class TaskWaitTimeoutError(TaskError, ExecutionTimeoutError):
	"""Waiting expired without cancelling the task worker. 等待到期，但不取消任务执行。"""

	def __init__(self, task_id: str, timeout_seconds: float) -> None:
		super().__init__(TaskErrorCode.WAIT_TIMEOUT, f"Task {task_id} did not settle within {timeout_seconds} seconds")
		self.task_id = task_id
		self.timeout_seconds = timeout_seconds


class CorrectableTaskError(CorrectableToolError):
	"""A model proposal was rejected before any business write. 模型提案在业务写入前被拒绝，可以纠正。"""


class TaskExecutionError(ExecutionError):
	"""Task execution failed; the durable attempt retains its evidence. 任务执行失败；持久尝试保留证据。"""

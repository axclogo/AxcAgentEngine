"""Typed task failures with explicit retry semantics. 具有明确重试语义的任务错误。"""

from enum import StrEnum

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


class TaskError(ExecutionAuthorityError):
	"""Domain failures must not silently become successful results. 领域错误不得静默转成成功结果。"""

	def __init__(self, code: TaskErrorCode, message: str) -> None:
		super().__init__(message)
		self.code = code
		self.retryable = False


class CorrectableTaskError(CorrectableToolError):
	"""A model proposal was rejected before any business write. 模型提案在业务写入前被拒绝，可以纠正。"""

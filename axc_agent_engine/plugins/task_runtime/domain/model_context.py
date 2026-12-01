"""Allowlisted model evidence without execution authority. 按白名单投影模型证据，不携带执行权限。"""

from pydantic import Field

from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.task_runtime.errors import TaskError, TaskErrorCode
from axc_agent_engine.plugins.task_runtime.models import (
	AcceptanceCheck,
	BranchReplacement,
	Constraint,
	Digest,
	Identifier,
	NonemptyText,
	ProtocolRecord,
	RequirementRef,
	RequirementRevision,
	TaskRecord,
	TaskResult,
	TaskStatus,
	VerificationRecord,
)
from axc_agent_engine.plugins.task_runtime.schema import content_hash


class DependencyContext(ProtocolRecord):
	scope_id: Identifier
	task_id: Identifier
	attempt_id: Identifier
	status: TaskStatus = Field(description="Authoritative persisted task status, not candidate output.")
	state_version: int = Field(ge=1)
	contract_hash: Digest
	result_hash: Digest
	requirements: tuple[RequirementRef, ...]
	requirement_sources: tuple[RequirementRevision, ...]
	constraints: tuple[Constraint, ...]
	objective: NonemptyText
	checks: tuple[AcceptanceCheck, ...]
	candidate: TaskResult
	verifications: tuple[VerificationRecord, ...]
	branch_replacements: tuple[BranchReplacement, ...]


def dependency_context(record: TaskRecord) -> DependencyContext:
	if record.status != TaskStatus.ACCEPTED or not record.attempts or record.attempts[-1].result is None:
		raise TaskError(TaskErrorCode.INVALID_CONTRACT, "Dependency has no accepted result")
	attempt = record.attempts[-1]
	if attempt.result is None or attempt.manifest is None:
		raise TaskError(TaskErrorCode.INVALID_CONTRACT, "Dependency has no recorded requirement sources")
	return DependencyContext(
		scope_id=record.contract.scope_id,
		task_id=record.contract.task_id,
		attempt_id=attempt.attempt_id,
		status=record.status,
		state_version=record.state_version,
		contract_hash=record.contract.digest,
		result_hash=content_hash(attempt.result.model_dump(mode="json")),
		requirements=record.contract.requirements,
		requirement_sources=attempt.manifest.requirements,
		constraints=record.contract.constraints,
		objective=record.contract.objective,
		checks=record.contract.checks,
		candidate=attempt.result,
		verifications=attempt.verifications,
		branch_replacements=attempt.branch_replacements,
	)


def dependency_context_hashes(records: list[TaskRecord]) -> tuple[str, ...]:
	return tuple(content_hash(dependency_context(record).model_dump(mode="json")) for record in records)


def task_output(record: TaskRecord) -> ToolOutput:
	"""Task observations are lossless protocol records. 任务观测是必须无损保留的协议记录。"""
	view = task_observation(record)
	key = f"task:{record.contract.scope_id}:{record.contract.task_id}"
	return ToolOutput(
		content=view, content_type="json", summary=f"任务状态：{record.status}", context_records={key: view}
	)


_CONTRACT_OBSERVATION_FIELDS = {
	"protocol_version",
	"scope_id",
	"task_id",
	"agent_name",
	"objective",
	"requirements",
	"constraints",
	"dependencies",
	"parent_task_id",
	"parent_attempt_id",
	"inputs",
	"output_schema",
	"checks",
	"policy",
}
_ATTEMPT_OBSERVATION_FIELDS = {
	"attempt_id",
	"status",
	"settlement",
	"reconciliation_required",
	"reconciliation",
	"branch_replacements",
	"result_submissions",
	"result",
	"verifications",
}


def task_observation(record: TaskRecord) -> dict:
	"""Expose outcomes and limitations, never worker credentials or local roots. 暴露结果与限制，不暴露执行凭证或本地根路径。"""
	from axc_agent_engine.plugins.task_runtime.domain.reconciliation import unknown_writes

	return {
		"unknown_writes": unknown_writes(record),
		"protocol_version": record.protocol_version,
		"contract": record.contract.model_dump(
			mode="json",
			include=_CONTRACT_OBSERVATION_FIELDS,
		),
		"contract_hash": record.contract.digest,
		"status": record.status.value,
		"state_version": record.state_version,
		"reason": record.reason,
		"cancellation_requested": record.cancellation_requested,
		"attempts": [
			{
				**attempt.model_dump(
					mode="json",
					exclude={"reconciliation": {"observations": {"__all__": {"blocked_versions"}}}},
					include=_ATTEMPT_OBSERVATION_FIELDS,
				),
				"result_hash": content_hash(attempt.result.model_dump(mode="json")) if attempt.result else None,
			}
			for attempt in record.attempts
		],
	}

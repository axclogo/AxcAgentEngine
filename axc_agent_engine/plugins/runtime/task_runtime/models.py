"""Versioned task records; no runtime objects on the wire. 版本化任务记录，协议不承载运行对象。"""

import json
from collections.abc import Mapping
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError, field_validator, model_validator

from axc_agent_engine.plugins.runtime.task_runtime.errors import InvalidTaskError, TaskErrorCode
from axc_agent_engine.plugins.runtime.task_runtime.schema import bind_artifact_schema, content_hash

if TYPE_CHECKING:
	from pydantic._internal._model_construction import ModelMetaclass as _PydanticMeta
else:
	_PydanticMeta = type(BaseModel)

Identifier = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_.:-]+$")]
NonemptyText = Annotated[str, Field(min_length=1, pattern=r"\S")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class _RecordMeta(_PydanticMeta):
	"""Translate constructor errors without changing Pydantic JSON validation. 转换构造异常，不改变 Pydantic JSON 校验模式。"""

	def __call__(cls, *args: Any, **data: Any) -> Any:
		try:
			return super().__call__(*args, **data)
		except ValidationError as exc:
			raise _invalid_record(cls.__name__, exc, data) from exc


def _invalid_record(name: str, error: ValidationError, value: Any) -> InvalidTaskError:
	if isinstance(value, str | bytes | bytearray):
		try:
			value = json.loads(value)
		except (json.JSONDecodeError, UnicodeDecodeError):
			return InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, f"{name}: {error}")
	identity = str(value.get("task_id", value.get("requirement_id", ""))) if isinstance(value, dict) else ""
	return InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, f"{name} {identity}: {error}")


class ProtocolRecord(BaseModel, metaclass=_RecordMeta):
	model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)
	protocol_version: Literal[1] = 1

	@classmethod
	def model_validate(cls, obj: Any, **kwargs: Any) -> Self:
		try:
			return super().model_validate(obj, **kwargs)
		except ValidationError as exc:
			raise _invalid_record(cls.__name__, exc, obj) from exc

	@classmethod
	def model_validate_json(cls, json_data: str | bytes | bytearray, **kwargs: Any) -> Self:
		try:
			return super().model_validate_json(json_data, **kwargs)
		except ValidationError as exc:
			raise _invalid_record(cls.__name__, exc, json_data) from exc

	def model_copy(self, *, update: Mapping[str, Any] | None = None, deep: bool = False) -> Self:
		if update is None:
			return super().model_copy(deep=deep)
		return type(self).model_validate({**self.model_dump(), **update})

	@field_validator("protocol_version", mode="before")
	@classmethod
	def integer_protocol_version(cls, value: object) -> object:
		if type(value) is not int:
			raise ValueError("protocol_version must be an integer")
		return value


class TaskStatus(StrEnum):
	DRAFT = "draft"
	READY = "ready"
	RUNNING = "running"
	SUBMITTED = "submitted"
	VERIFYING = "verifying"
	ACCEPTED = "accepted"
	BLOCKED = "blocked"
	FAILED = "failed"
	CANCEL_REQUESTED = "cancel_requested"
	CANCELLED = "cancelled"
	SUPERSEDED = "superseded"


class AttemptStatus(StrEnum):
	RUNNING = "running"
	FINISHED = "finished"
	FAILED = "failed"
	CANCELLED = "cancelled"
	INTERRUPTED = "interrupted"


class SettlementStatus(StrEnum):
	KNOWN = "known"
	UNKNOWN = "outcome_unknown"


class EffectResolution(StrEnum):
	"""Host conclusion after independent side-effect inspection. 宿主独立核查副作用后的结论。"""

	SAFE_TO_RETRY = "safe_to_retry"
	STOP_WITH_KNOWN_EFFECTS = "stop_with_known_effects"


class RequirementVersion(ProtocolRecord):
	task_id: Identifier
	requirement_id: Identifier
	revision: int = Field(ge=1)
	latest_revision: int = Field(ge=1)

	@property
	def is_current(self) -> bool:
		return self.revision == self.latest_revision


class RequirementCheck(ProtocolRecord):
	task_id: Identifier
	versions: tuple[RequirementVersion, ...]

	@property
	def is_current(self) -> bool:
		return all(version.is_current for version in self.versions)


class RequirementRef(ProtocolRecord):
	requirement_id: Identifier
	revision: int = Field(ge=1)


class Constraint(ProtocolRecord):
	constraint_id: Identifier
	text: NonemptyText
	kind: Literal["semantic", "allowed_paths", "forbidden_capabilities"] = "semantic"
	values: tuple[str, ...] = ()

	@model_validator(mode="after")
	def validate_machine_constraint(self) -> Self:
		if self.kind != "semantic" and (not self.values or any(not value.strip() for value in self.values)):
			raise ValueError("Machine-enforced constraints require explicit values")
		return self


class RequirementRevision(ProtocolRecord):
	scope_id: Identifier
	requirement_id: Identifier
	revision: int = Field(ge=1)
	source_text: NonemptyText
	constraints: tuple[Constraint, ...] = ()
	unresolved: tuple[str, ...] = ()


class ArtifactRef(ProtocolRecord):
	protocol_version: Literal[1] = Field(...)
	scope_id: Identifier
	artifact_id: Digest
	content_hash: Digest
	size: int = Field(ge=0)
	media_type: NonemptyText
	producer_task_id: Identifier
	producer_attempt_id: Identifier


class AcceptanceCheck(ProtocolRecord):
	check_id: Identifier
	verifier_id: Identifier
	requirement_ids: tuple[Identifier, ...] = Field(min_length=1)
	rule: dict[str, JsonValue] = Field(default_factory=dict)


class ExecutionPolicy(ProtocolRecord):
	max_result_submissions: int = Field(default=3, ge=1, le=100)
	max_attempts: int = Field(default=1, ge=1, le=100)
	max_depth: int = Field(default=5, ge=1, le=100)
	max_children: int = Field(default=20, ge=0, le=1000)
	max_total_tasks: int = Field(default=1000, ge=1, le=100000)
	execution_timeout_seconds: int = Field(default=600, ge=1, le=86400)
	lease_seconds: int = Field(default=60, ge=1, le=3600)
	required_input_bytes: int = Field(default=64000, ge=1)


class WorkspaceSpec(ProtocolRecord):
	base_revision: Annotated[str, Field(pattern=r"^(?:[a-f0-9]{40}|[a-f0-9]{64})$")]
	allowed_paths: tuple[NonemptyText, ...] = Field(min_length=1)
	apply_dependency_patches: bool = False

	@model_validator(mode="after")
	def validate_paths(self) -> Self:
		from pathlib import PurePosixPath

		for value in self.allowed_paths:
			path = PurePosixPath(value)
			if path.is_absolute() or ".." in path.parts or ".git" in path.parts or "\\" in value:
				raise ValueError("Workspace paths must be relative and cannot escape or include .git")
		return self


class WorkspaceRecord(ProtocolRecord):
	root: NonemptyText
	base_revision: NonemptyText
	contains_effects: bool = False
	allowed_paths: tuple[tuple[str, ...], ...] = ()
	release_status: Literal["available", "releasing", "released"] = "available"
	patch: ArtifactRef | None = None


class TaskContract(ProtocolRecord):
	scope_id: Identifier
	task_id: Identifier
	agent_name: Identifier
	objective: NonemptyText
	requirements: tuple[RequirementRef, ...] = Field(min_length=1)
	constraints: tuple[Constraint, ...] = ()
	dependencies: tuple[Identifier, ...] = ()
	parent_task_id: Identifier | None = None
	parent_attempt_id: Identifier | None = None
	inputs: tuple[ArtifactRef, ...] = ()
	output_schema: dict[str, JsonValue]
	checks: tuple[AcceptanceCheck, ...] = Field(min_length=1)
	policy: ExecutionPolicy = Field(default_factory=ExecutionPolicy)
	workspace: WorkspaceSpec | None = None

	@field_validator("output_schema")
	@classmethod
	def freeze_output_schema(cls, value: dict) -> dict:
		return bind_artifact_schema(value)

	@model_validator(mode="after")
	def validate_contract(self) -> Self:
		if (self.parent_task_id is None) != (self.parent_attempt_id is None):
			raise ValueError("Parent task and parent attempt must be supplied together")
		refs = [ref.requirement_id for ref in self.requirements]
		if len(refs) != len(set(refs)):
			raise ValueError("Requirement references must be unique")
		if len(self.dependencies) != len(set(self.dependencies)) or self.task_id in self.dependencies:
			raise ValueError("Dependencies must be unique and cannot include the task itself")
		check_ids = [check.check_id for check in self.checks]
		if len(check_ids) != len(set(check_ids)):
			raise ValueError("Acceptance check IDs must be unique")
		covered = {ref for check in self.checks for ref in check.requirement_ids}
		if covered != set(refs):
			raise ValueError("Acceptance checks must cover exactly the referenced requirements")
		if any(ref.scope_id != self.scope_id for ref in self.inputs):
			raise ValueError("Input artifacts must belong to the task scope")
		return self

	@property
	def digest(self) -> str:
		return content_hash(self.model_dump(mode="json"))


class CandidateOutput(ProtocolRecord):
	# Candidate claims are not independent acceptance. 候选声明不等于独立验收。
	model_config = ConfigDict(json_schema_extra={"description": "Candidate claims are not independent acceptance."})

	output: JsonValue
	completed_requirements: tuple[Identifier, ...]
	unfulfilled_requirements: tuple[Identifier, ...] = ()
	artifacts: tuple[ArtifactRef, ...] = Field(
		default=(), description="Complete stored ArtifactRef objects; never IDs."
	)


class TaskResult(CandidateOutput):
	task_id: Identifier
	attempt_id: Identifier
	contract_hash: Digest

	@model_validator(mode="after")
	def unique_references(self) -> Self:
		ids = (*self.completed_requirements, *self.unfulfilled_requirements)
		if len(ids) != len(set(ids)):
			raise ValueError("Result requirement IDs must be unique and disjoint")
		if len({ref.artifact_id for ref in self.artifacts}) != len(self.artifacts):
			raise ValueError("Result artifact references must be unique")
		return self


class TaskSubmission(ProtocolRecord):
	contract: TaskContract
	idempotency_key: Identifier


class ContextManifest(ProtocolRecord):
	task_id: Identifier
	attempt_id: Identifier
	contract_hash: Digest
	requirements: tuple[RequirementRevision, ...]
	input_artifacts: tuple[ArtifactRef, ...]
	dependency_contexts: tuple[Digest, ...] = ()
	prompt_hash: Digest
	prompt_bytes: int = Field(ge=0)
	builder_version: Literal[2] = 2


class VerificationRecord(ProtocolRecord):
	check_id: Identifier
	verifier_id: Identifier
	contract_hash: Digest
	result_hash: Digest
	passed: bool
	evidence: tuple[ArtifactRef, ...] = ()
	detail: NonemptyText


class TaskEffect(ProtocolRecord):
	effect_id: Identifier
	tool_name: NonemptyText
	arguments_hash: Digest
	arguments: dict[str, JsonValue]
	partial_result: JsonValue = None
	status: Literal["in_flight", "known", "outcome_unknown"] = "in_flight"
	started_at: float
	boundary: Literal["external", "workspace"] = "external"


class ToolObservation(ProtocolRecord):
	tool_call_id: NonemptyText
	tool_name: NonemptyText
	arguments: dict[str, JsonValue]
	is_read_only: Literal[True] = True
	started_at: float
	blocked_versions: dict[str, int]
	success: bool | None = None
	result: JsonValue = None
	summary: str = ""


class ReconciliationEvidence(ProtocolRecord):
	tool_call_id: NonemptyText
	finding: NonemptyText


class EffectObservation(ProtocolRecord):
	effect_id: Identifier
	observed: Literal["applied", "not_applied", "partial"]


class ReconciliationProposal(ProtocolRecord):
	task_id: Identifier
	expected_version: int = Field(ge=1)
	resolution: Literal["safe_to_retry", "stop_with_known_effects"]
	evidence: tuple[ReconciliationEvidence, ...] = Field(min_length=1)
	effects: tuple[EffectObservation, ...]


class ReconciliationApproval(ProtocolRecord):
	status: Literal["approved", "not_required"]
	request_id: Identifier | None = None

	@model_validator(mode="after")
	def require_request_identity(self) -> Self:
		if (self.status == "approved") != (self.request_id is not None):
			raise ValueError("Approved reconciliation requires its request ID; no approval uses null")
		return self


class ReconciliationRecord(ReconciliationProposal):
	reconciled_by_task_id: Identifier
	reconciled_by_attempt_id: Identifier
	created_at: float
	approval: ReconciliationApproval
	observations: tuple[ToolObservation, ...]


class ReconciliationRun(ProtocolRecord):
	run_id: Identifier
	attempt_id: Identifier
	blocked_version: int = Field(ge=1)
	worker_id: Identifier
	started_at: float
	expires_at: float
	status: Literal["running", "completed", "no_conclusion"] = "running"
	error: str = ""


class BranchReplacement(ProtocolRecord):
	failed_task_id: Identifier
	replacement_task_id: Identifier
	reason: NonemptyText
	failed_attempt_id: Identifier | None
	replacement_attempt_id: Identifier
	replacement_result_hash: Digest
	requirements: tuple[RequirementRef, ...]
	created_at: float


class AttemptRecord(ProtocolRecord):
	attempt_id: Identifier
	result_submissions: int = Field(default=0, ge=0)
	proposed_result: TaskResult | None = None
	reconciliation: ReconciliationRecord | None = None
	branch_replacements: tuple[BranchReplacement, ...] = ()
	run_id: Identifier
	worker_id: Identifier
	fence: int = Field(ge=1)
	lease_until: float
	status: AttemptStatus = AttemptStatus.RUNNING
	settlement: SettlementStatus = SettlementStatus.KNOWN
	reconciliation_required: bool = False
	manifest: ContextManifest | None = None
	result: TaskResult | None = None
	verifications: tuple[VerificationRecord, ...] = ()
	error: str = ""
	effects: tuple[TaskEffect, ...] = ()
	workspace: WorkspaceRecord | None = None


class TaskRecord(ProtocolRecord):
	contract: TaskContract
	status: TaskStatus = TaskStatus.DRAFT
	state_version: int = Field(default=1, ge=1)
	attempts: tuple[AttemptRecord, ...] = ()
	reconciliation_runs: tuple[ReconciliationRun, ...] = ()
	reason: str = ""
	cancellation_requested: bool = False


class TaskEvent(ProtocolRecord):
	reconciliation_run_id: Identifier | None = None
	event_id: Identifier
	task_id: Identifier
	sequence: int = Field(ge=1)
	state_version: int = Field(ge=1)
	status: TaskStatus
	reason: str
	created_at: float


class TaskLease(ProtocolRecord):
	scope_id: Identifier
	task_id: Identifier
	attempt_id: Identifier
	worker_id: Identifier
	fence: int = Field(ge=1)


class TaskQuery(ProtocolRecord):
	"""Scope-local filters with an exclusive task-ID cursor. 作用域内过滤，任务 ID 游标不包含自身。"""

	statuses: tuple[TaskStatus, ...] = tuple(TaskStatus)
	parent_task_id: Identifier | None = None
	roots_only: bool = False
	agent_name: Identifier | None = None
	after: Identifier | Literal[""] = ""
	limit: Annotated[int, Field(ge=1, le=1000)] = 100

	@model_validator(mode="after")
	def consistent_filters(self) -> Self:
		if not self.statuses or len(set(self.statuses)) != len(self.statuses):
			raise ValueError("statuses must be nonempty and unique")
		if self.roots_only and self.parent_task_id is not None:
			raise ValueError("roots_only and parent_task_id cannot be combined")
		return self


class TaskPage(ProtocolRecord):
	items: tuple[TaskRecord, ...]
	next_cursor: Identifier | None = None

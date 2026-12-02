"""Agent proposals cannot select their own authority or ancestry. Agent 提案不能自定权限来源或父任务。"""

from pydantic import ConfigDict, Field, JsonValue, field_validator

from axc_agent_engine.plugins.runtime.task_runtime.models import (
	AcceptanceCheck,
	ArtifactRef,
	Constraint,
	ExecutionPolicy,
	Identifier,
	NonemptyText,
	ProtocolRecord,
	WorkspaceSpec,
)
from axc_agent_engine.plugins.runtime.task_runtime.schema import bind_artifact_schema


class Delegation(ProtocolRecord):
	# Propose local work; authority and inherited constraints belong to the kernel. 仅提议局部工作，权限与继承约束由内核确定。
	model_config = ConfigDict(
		json_schema_extra={
			"description": "Propose local work; authority and inherited constraints belong to the kernel."
		}
	)

	task_id: Identifier = Field(description="Proposed new task ID; it exists only after successful submission.")
	idempotency_key: Identifier
	agent_name: Identifier
	objective: NonemptyText = Field(
		description="Local goal subordinate to original requirements and inherited constraints."
	)
	requirement_ids: tuple[Identifier, ...] = Field(
		min_length=1,
		description="Select parent requirement IDs; versions are inherited.",
	)
	additional_constraints: tuple[Constraint, ...] = Field(
		default=(),
		description="Additional constraints only; inherited IDs must not be repeated or overridden.",
	)
	dependencies: tuple[Identifier, ...] = Field(
		default=(),
		description="Persisted task IDs, or IDs in the same atomic batch.",
	)
	inputs: tuple[ArtifactRef, ...] = Field(
		default=(),
		description="Complete stored references including producer and hashes; never ID strings.",
	)
	output_schema: dict[str, JsonValue] = Field(
		description=(
			"JSON Schema for candidate.output. For an artifact reference use "
			'{"$ref":"#/$defs/ArtifactRef"}, at the root or within a property/items schema. '
			"The engine binds its exact reserved definition into the contract before hashing; "
			"do not handwrite or override ArtifactRef fields. Candidate artifacts remain full references."
		)
	)
	checks: tuple[AcceptanceCheck, ...] = Field(min_length=1)
	policy: ExecutionPolicy | None = Field(
		default=None,
		description="Omit to inherit contract.policy unchanged. If supplied, no limit may increase.",
	)
	workspace: WorkspaceSpec | None = None

	@field_validator("output_schema")
	@classmethod
	def freeze_output_schema(cls, value: dict) -> dict:
		return bind_artifact_schema(value)


class TaskSelector(ProtocolRecord):
	task_id: Identifier = Field(
		description=(
			"Exact persisted ID of the current task or a descendant; no ancestors, siblings or unsubmitted tasks."
		)
	)


class TaskCancellation(TaskSelector):
	expected_version: int = Field(ge=1)
	reason: NonemptyText


class TaskWait(TaskSelector):
	task_id: Identifier = Field(description="Exact persisted descendant task ID; cannot wait on self or ancestors.")
	timeout_seconds: float = Field(default=60, gt=0, le=86400)


class DelegationBatch(ProtocolRecord):
	tasks: tuple[Delegation, ...] = Field(min_length=1, max_length=1000)


class ArtifactPublication(ProtocolRecord):
	content: str = Field(max_length=1000000)
	media_type: NonemptyText

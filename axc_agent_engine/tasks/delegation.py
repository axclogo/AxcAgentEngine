"""Agent proposals cannot select their own authority or ancestry. Agent 提案不能自定权限来源或父任务。"""

from pydantic import ConfigDict, Field, JsonValue, field_validator

from axc_agent_engine.runtime.execution_slots import execution_scope
from axc_agent_engine.tasks.contracts import (
	AcceptanceCheck,
	ArtifactRef,
	Constraint,
	ExecutionPolicy,
	Identifier,
	NonemptyText,
	ProtocolRecord,
	TaskContract,
	TaskRecord,
	TaskStatus,
	TaskSubmission,
	WorkspaceSpec,
)
from axc_agent_engine.tasks.errors import TaskError, TaskErrorCode
from axc_agent_engine.tasks.runtime import TaskRuntime
from axc_agent_engine.tasks.schema import bind_artifact_schema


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


class TaskAccess:
	def __init__(self, runtime: TaskRuntime, allowed: frozenset[str], denied: frozenset[str]) -> None:
		self.runtime = runtime
		self.allowed = allowed
		self.denied = denied

	def allows(self, agent_name: str) -> bool:
		return agent_name not in self.denied and (not self.allowed or agent_name in self.allowed)

	async def proposal(self, proposal: Delegation) -> TaskSubmission:
		parent = await self._parent()
		for check in proposal.checks:
			self.runtime.resources.verifiers.validate_check(check, model_proposal=True)
		if not self.allows(proposal.agent_name):
			raise TaskError(TaskErrorCode.FORBIDDEN, "Target agent is not allowed")
		refs = {ref.requirement_id: ref for ref in parent.contract.requirements}
		if not set(proposal.requirement_ids) <= refs.keys():
			raise TaskError(TaskErrorCode.FORBIDDEN, "Cannot introduce requirements outside the parent task")
		contract = TaskContract(
			scope_id=parent.contract.scope_id,
			task_id=proposal.task_id,
			agent_name=proposal.agent_name,
			objective=proposal.objective,
			requirements=tuple(refs[key] for key in proposal.requirement_ids),
			constraints=(*parent.contract.constraints, *proposal.additional_constraints),
			dependencies=proposal.dependencies,
			parent_task_id=parent.contract.task_id,
			parent_attempt_id=parent.attempts[-1].attempt_id,
			inputs=proposal.inputs,
			output_schema=proposal.output_schema,
			checks=proposal.checks,
			policy=proposal.policy or parent.contract.policy,
			workspace=proposal.workspace,
		)
		return TaskSubmission(contract=contract, idempotency_key=proposal.idempotency_key)

	async def authorize(self, task_id: str) -> TaskRecord:
		parent = await self._parent()
		record = current = await self.runtime.get(task_id)
		while current.contract.task_id != parent.contract.task_id:
			if current.contract.parent_task_id is None:
				raise TaskError(TaskErrorCode.FORBIDDEN, "Task is outside this delegation tree")
			current = await self.runtime.get(current.contract.parent_task_id)
		return record

	async def _parent(self) -> TaskRecord:
		from axc_agent_engine.tasks.binding import current_binding

		binding = current_binding()
		if binding is not None:
			if binding.service is not self.runtime.service:
				raise TaskError(TaskErrorCode.FORBIDDEN, "Delegation runtime does not own this attempt")
			await binding.guard()
			if binding.reconciliation_run_id:
				return await self.runtime.get(binding.lease.task_id)
		scope = execution_scope()
		if scope is None:
			raise TaskError(TaskErrorCode.FORBIDDEN, "Delegation tools require an executing task contract")
		parent = await self.runtime.get(scope.task_id)
		if parent.status != TaskStatus.RUNNING:
			raise TaskError(TaskErrorCode.INVALID_TRANSITION, "Parent no longer permits delegation")
		return parent

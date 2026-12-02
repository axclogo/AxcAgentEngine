"""Authorized task delegation implementation. 授权任务委派实现。"""

from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import TaskBinding, current_binding
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution_scope import execution_scope
from axc_agent_engine.plugins.runtime.task_runtime.domain.runtime import TaskRuntime
from axc_agent_engine.plugins.runtime.task_runtime.errors import InvalidTaskError, TaskConflictError, TaskErrorCode
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	ArtifactRef,
	TaskContract,
	TaskRecord,
	TaskStatus,
	TaskSubmission,
)
from axc_agent_engine.plugins.runtime.task_runtime.proposals import (
	ArtifactPublication,
	Delegation,
	DelegationBatch,
	TaskCancellation,
	TaskSelector,
	TaskWait,
)


class TaskAccess:
	def __init__(self, runtime: TaskRuntime, allowed: frozenset[str], denied: frozenset[str]) -> None:
		self._runtime = runtime
		self.allowed = allowed
		self.denied = denied

	def allows(self, agent_name: str) -> bool:
		return agent_name not in self.denied and (not self.allowed or agent_name in self.allowed)

	async def proposal(self, proposal: Delegation) -> TaskSubmission:
		parent = await self._parent()
		for check in proposal.checks:
			self._runtime.resources.verifiers._validate_check(check, model_proposal=True)
		if not self.allows(proposal.agent_name):
			raise InvalidTaskError(TaskErrorCode.FORBIDDEN, "Target agent is not allowed")
		refs = {ref.requirement_id: ref for ref in parent.contract.requirements}
		if not set(proposal.requirement_ids) <= refs.keys():
			raise InvalidTaskError(TaskErrorCode.FORBIDDEN, "Cannot introduce requirements outside the parent task")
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
		record = current = await self._runtime.get_task(task_id)
		while current.contract.task_id != parent.contract.task_id:
			if current.contract.parent_task_id is None:
				raise InvalidTaskError(TaskErrorCode.FORBIDDEN, "Task is outside this delegation tree")
			current = await self._runtime.get_task(current.contract.parent_task_id)
		return record

	async def _parent(self) -> TaskRecord:
		from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import current_binding

		binding = current_binding()
		if binding is not None:
			if binding.service is not self._runtime.service:
				raise InvalidTaskError(TaskErrorCode.FORBIDDEN, "Delegation runtime does not own this attempt")
			await binding.guard()
			if binding.reconciliation_run_id:
				return await self._runtime.get_task(binding.lease.task_id)
		scope = execution_scope()
		if scope is None:
			raise InvalidTaskError(TaskErrorCode.FORBIDDEN, "Delegation tools require an executing task contract")
		parent = await self._runtime.get_task(scope.task_id)
		if parent.status != TaskStatus.RUNNING:
			raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "Parent no longer permits delegation")
		return parent

	def parameter_schema(self, schema: dict) -> dict:
		return self._runtime.resources.verifiers._parameter_schema(schema)

	def output(self, record: TaskRecord) -> ToolOutput:
		from axc_agent_engine.plugins.runtime.task_runtime.domain.model_context import task_output

		return task_output(record)

	def reconciliation_tool(self) -> ToolDefinition:
		from axc_agent_engine.plugins.runtime.task_runtime.domain.reconciliation_tool import reconciliation_tool

		return reconciliation_tool()

	async def validate_delegation(self, proposal: Delegation) -> None:
		submission = await self.proposal(proposal)
		await self._runtime._validate_submission(submission.contract, submission.idempotency_key)

	async def validate_selector(self, request: TaskSelector) -> None:
		record = await self.authorize(request.task_id)
		if isinstance(request, TaskCancellation) and record.state_version != request.expected_version:
			raise TaskConflictError(TaskErrorCode.REVISION_CONFLICT, "Task changed concurrently")

	async def validate_batch(self, batch: DelegationBatch) -> None:
		for proposal in batch.tasks:
			submission = await self.proposal(proposal)
			await self._runtime._validate_resources(submission.contract)

	async def delegate(self, proposal: Delegation) -> TaskRecord:
		submission = await self.proposal(proposal)
		return await self._runtime.submit_task(submission.contract, submission.idempotency_key)

	async def delegate_batch(self, batch: DelegationBatch) -> list[TaskRecord]:
		submissions = tuple([await self.proposal(proposal) for proposal in batch.tasks])
		await self._runtime.submit_tasks(submissions)
		return await self._runtime.execute_tasks(tuple(item.contract.task_id for item in submissions))

	async def wait(self, request: TaskWait) -> TaskRecord:
		await self.authorize(request.task_id)
		return await self._runtime.wait_task(request.task_id, timeout_seconds=request.timeout_seconds)

	async def cancel(self, request: TaskCancellation) -> TaskRecord:
		await self.authorize(request.task_id)
		return await self._runtime.cancel_task(
			request.task_id, expected_version=request.expected_version, reason=request.reason
		)

	def validate_publication(self) -> None:
		self._publication_binding()

	def _publication_binding(self) -> TaskBinding:
		binding = current_binding()
		if binding is None or binding.service is not self._runtime.service:
			raise InvalidTaskError(TaskErrorCode.FORBIDDEN, "Artifact publication requires the current task attempt")
		return binding

	async def publish(self, request: ArtifactPublication) -> ArtifactRef:
		binding = self._publication_binding()
		return await self._runtime.publish_artifact(binding.lease, request.content.encode("utf-8"), request.media_type)

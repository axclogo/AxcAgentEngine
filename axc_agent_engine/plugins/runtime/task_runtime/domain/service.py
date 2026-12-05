"""Atomic task commands over a scope-bound host store. 基于作用域宿主存储的原子任务命令。"""

from __future__ import annotations

import uuid

from pydantic import TypeAdapter, ValidationError

from axc_agent_engine.plugins.runtime.task_runtime.domain.ownership import (
	check_ancestors,
	executing_task,
	lease_for,
	owned_task,
	replace_attempt,
)
from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import check_parent, check_requirements
from axc_agent_engine.plugins.runtime.task_runtime.domain.state import transition
from axc_agent_engine.plugins.runtime.task_runtime.errors import (
	InvalidTaskError,
	TaskConflictError,
	TaskErrorCode,
	TaskHostActionRequiredError,
)
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	AttemptRecord,
	ContextManifest,
	Identifier,
	SettlementStatus,
	TaskContract,
	TaskEvent,
	TaskLease,
	TaskPage,
	TaskQuery,
	TaskRecord,
	TaskResult,
	TaskStatus,
	TaskSubmission,
	VerificationRecord,
	WorkspaceRecord,
)
from axc_agent_engine.plugins.runtime.task_runtime.ports import TaskStore, TaskTransaction
from axc_agent_engine.plugins.runtime.task_runtime.schema import validate_output


class TaskService:
	def __init__(self, store: TaskStore, scope_id: str) -> None:
		self.scope_id = TypeAdapter(Identifier).validate_python(scope_id, strict=True)
		self.store = store

	async def submit(self, contract: TaskContract, idempotency_key: str) -> TaskRecord:
		snapshot = self._submission_snapshot(contract, idempotency_key)
		return await self.store.transact(self.scope_id, lambda tx: _submit(tx, snapshot, idempotency_key))

	async def validate_submission(self, contract: TaskContract, idempotency_key: str) -> None:
		"""Read-only preflight; submit rechecks atomically. 只读预检，提交时仍在事务内重新校验。"""
		snapshot = self._submission_snapshot(contract, idempotency_key)
		await self.store.transact(self.scope_id, lambda tx: _check_submission(tx, snapshot, idempotency_key))

	def _submission_snapshot(self, contract: TaskContract, idempotency_key: str) -> TaskContract:
		try:
			TypeAdapter(Identifier).validate_python(idempotency_key, strict=True)
		except ValidationError as exc:
			raise InvalidTaskError(
				TaskErrorCode.INVALID_CONTRACT, f"Task {contract.task_id}: invalid idempotency_key"
			) from exc
		if contract.scope_id != self.scope_id:
			raise InvalidTaskError(TaskErrorCode.FORBIDDEN, "Task belongs to another scope")
		return TaskContract.model_validate_json(contract.model_dump_json())

	async def get(self, task_id: str) -> TaskRecord:
		return await self.store.read(self.scope_id, lambda tx: tx.task(task_id))

	async def submit_many(self, submissions: tuple[TaskSubmission, ...]) -> list[TaskRecord]:
		from graphlib import CycleError, TopologicalSorter

		snapshots = [TaskSubmission.model_validate_json(item.model_dump_json()) for item in submissions]
		by_id = {item.contract.task_id: item for item in snapshots}
		if not snapshots or len(by_id) != len(snapshots):
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Batch must contain unique task IDs")
		if any(item.contract.scope_id != self.scope_id for item in snapshots):
			raise InvalidTaskError(TaskErrorCode.FORBIDDEN, "Batch contains another scope")
		graph = {key: set(item.contract.dependencies) & by_id.keys() for key, item in by_id.items()}
		try:
			ordered = tuple(TopologicalSorter(graph).static_order())
		except CycleError as exc:
			raise InvalidTaskError(TaskErrorCode.DEPENDENCY_CYCLE, "Batch dependency cycle") from exc

		def apply(tx: TaskTransaction) -> list[TaskRecord]:
			for task_id in ordered:
				item = by_id[task_id]
				_submit(tx, item.contract, item.idempotency_key)
			return [tx.task(item.contract.task_id) for item in snapshots]

		return await self.store.transact(self.scope_id, apply)

	async def query_tasks(self, query: TaskQuery) -> TaskPage:
		if not isinstance(query, TaskQuery):
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "query must be TaskQuery")
		return await self.store.read(self.scope_id, lambda tx: _query_tasks(tx, query))

	async def list_tasks(self) -> list[TaskRecord]:
		return await self.store.read(self.scope_id, lambda tx: tx.tasks())

	async def iter_tasks(self, statuses: tuple[str, ...]):
		"""Page active records without loading completed history. 分页读取活动记录，不加载已完成历史。"""
		after = ""
		while True:

			def select(tx: TaskTransaction, cursor: str = after) -> list[TaskRecord]:
				return tx.select_tasks(statuses, cursor)

			page = await self.store.read(self.scope_id, select)
			if not page:
				return
			for record in page:
				yield record
			after = page[-1].contract.task_id

	async def events(self, task_id: str, after_sequence: int = 0) -> list[TaskEvent]:
		if type(after_sequence) is not int or after_sequence < 0:
			raise InvalidTaskError(
				TaskErrorCode.INVALID_CONTRACT, f"Task {task_id}: after_sequence must be non-negative"
			)
		return await self.store.read(self.scope_id, lambda tx: tx.events(task_id, after_sequence))

	async def claim(self, task_id: str, worker_id: str, expected_version: int) -> TaskLease:
		TypeAdapter(Identifier).validate_python(worker_id, strict=True)

		def apply(tx: TaskTransaction) -> TaskLease:
			record = tx.task(task_id)
			_check_version(record, expected_version)
			check_requirements(tx, record.contract)
			check_ancestors(tx, record.contract)
			_require_dependencies(tx, record.contract)
			if len(record.attempts) >= record.contract.policy.max_attempts:
				raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "Attempt budget exhausted")
			updated = transition(record, TaskStatus.RUNNING, "claimed")
			attempt = AttemptRecord(
				attempt_id=uuid.uuid4().hex,
				run_id=uuid.uuid4().hex,
				worker_id=worker_id,
				fence=len(record.attempts) + 1,
				lease_until=tx.now + record.contract.policy.lease_seconds,
			)
			updated = updated.model_copy(update={"attempts": (*record.attempts, attempt)})
			tx.save_task(updated)
			return lease_for(updated)

		return await self.store.transact(self.scope_id, apply)

	async def renew(self, lease: TaskLease) -> TaskRecord:
		self.check_scope(lease)

		def apply(tx: TaskTransaction) -> TaskRecord:
			record = owned_task(tx, lease)
			if record.status not in {TaskStatus.RUNNING, TaskStatus.SUBMITTED, TaskStatus.VERIFYING}:
				raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "Task no longer permits execution")
			check_ancestors(tx, record.contract)
			attempt = record.attempts[-1].model_copy(
				update={"lease_until": tx.now + record.contract.policy.lease_seconds}
			)
			updated = replace_attempt(record, attempt).model_copy(update={"state_version": record.state_version + 1})
			tx.save_task(updated)
			return updated

		return await self.store.transact(self.scope_id, apply)

	async def attach_context(self, lease: TaskLease, manifest: ContextManifest) -> TaskRecord:
		from axc_agent_engine.plugins.runtime.task_runtime.domain.context import required_artifacts
		from axc_agent_engine.plugins.runtime.task_runtime.domain.model_context import dependency_context_hashes

		self.check_scope(lease)
		manifest = ContextManifest.model_validate_json(manifest.model_dump_json(warnings=False))

		def apply(tx: TaskTransaction) -> TaskRecord:
			record = executing_task(tx, lease)
			if record.attempts[-1].manifest is not None:
				raise TaskConflictError(
					TaskErrorCode.INVALID_TRANSITION, "Context can be attached once before submission"
				)
			if (manifest.task_id, manifest.attempt_id, manifest.contract_hash) != (
				lease.task_id,
				lease.attempt_id,
				record.contract.digest,
			):
				raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Context belongs to another execution")
			if manifest.requirements != check_requirements(tx, record.contract):
				raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Context omits or changes requirement revisions")
			_require_dependencies(tx, record.contract)
			dependencies = [tx.task(key) for key in record.contract.dependencies]
			if manifest.input_artifacts != required_artifacts(record, dependencies):
				raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Context omits or changes input artifacts")
			if manifest.dependency_contexts != dependency_context_hashes(dependencies):
				raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Context omits or changes dependency evidence")
			if manifest.prompt_bytes > record.contract.policy.required_input_bytes:
				raise InvalidTaskError(
					TaskErrorCode.REQUIRED_INPUT_OVERFLOW, "Context exceeds the declared input budget"
				)
			attempt = record.attempts[-1].model_copy(update={"manifest": manifest})
			updated = replace_attempt(record, attempt).model_copy(update={"state_version": record.state_version + 1})
			tx.save_task(updated)
			return updated

		return await self.store.transact(self.scope_id, apply)

	async def attach_workspace(self, lease: TaskLease, workspace: WorkspaceRecord) -> None:
		self.check_scope(lease)
		workspace = WorkspaceRecord.model_validate_json(workspace.model_dump_json(warnings=False))

		def apply(tx: TaskTransaction) -> None:
			record = owned_task(tx, lease)
			if record.status != TaskStatus.RUNNING or record.attempts[-1].workspace is not None:
				raise TaskConflictError(
					TaskErrorCode.INVALID_TRANSITION, "Workspace may only be attached once before execution"
				)
			if record.contract.workspace is None or record.contract.workspace.base_revision != workspace.base_revision:
				raise TaskConflictError(TaskErrorCode.REVISION_CONFLICT, "Workspace does not match the contract base")
			attempt = record.attempts[-1].model_copy(update={"workspace": workspace})
			tx.save_task(
				replace_attempt(record, attempt).model_copy(update={"state_version": record.state_version + 1})
			)

		await self.store.transact(self.scope_id, apply)

	async def submit_result(self, lease: TaskLease, result: TaskResult) -> TaskRecord:
		self.check_scope(lease)
		snapshot = TaskResult.model_validate_json(result.model_dump_json())
		return await self.store.transact(self.scope_id, lambda tx: _submit_result(tx, lease, snapshot))

	async def activate(self, task_id: str, expected_version: int) -> TaskRecord:
		def apply(tx: TaskTransaction) -> TaskRecord:
			record = tx.task(task_id)
			_check_version(record, expected_version)
			if record.reason != "dependencies_pending" or record.cancellation_requested:
				raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "Task is not waiting on dependencies")
			check_requirements(tx, record.contract)
			_require_dependencies(tx, record.contract)
			updated = transition(record, TaskStatus.READY, "dependencies_accepted")
			tx.save_task(updated)
			return updated

		return await self.store.transact(self.scope_id, apply)

	def check_scope(self, lease: TaskLease) -> None:
		TaskLease.model_validate_json(lease.model_dump_json(warnings=False))
		if lease.scope_id != self.scope_id:
			raise InvalidTaskError(TaskErrorCode.FORBIDDEN, "Lease belongs to another scope")

	async def cancel(self, task_id: str, expected_version: int | None, reason: str) -> TaskRecord:
		from axc_agent_engine.plugins.runtime.task_runtime.domain.lifecycle import cancel_task

		if not isinstance(reason, str) or not reason.strip():
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, f"Task {task_id}: cancellation requires a reason")
		return await self.store.transact(self.scope_id, lambda tx: cancel_task(tx, task_id, expected_version, reason))

	async def settle(self, lease: TaskLease, error: str, settlement: SettlementStatus) -> TaskRecord:
		from axc_agent_engine.plugins.runtime.task_runtime.domain.lifecycle import settle_attempt

		self.check_scope(lease)
		return await self.store.transact(self.scope_id, lambda tx: settle_attempt(tx, lease, error, settlement))

	async def cancel_owned(self, lease: TaskLease, reason: str, settlement: SettlementStatus) -> TaskRecord:
		from axc_agent_engine.plugins.runtime.task_runtime.domain.lifecycle import cancel_owned

		self.check_scope(lease)
		return await self.store.transact(self.scope_id, lambda tx: cancel_owned(tx, lease, reason, settlement))

	async def recover(self) -> list[TaskRecord]:
		from axc_agent_engine.plugins.runtime.task_runtime.domain.lifecycle import recover_expired

		return await self.store.transact(self.scope_id, recover_expired)

	async def resolve(self, task_id: str, expected_version: int, resolution: str) -> TaskRecord:
		from axc_agent_engine.plugins.runtime.task_runtime.domain.lifecycle import reconcile_task

		return await self.store.transact(
			self.scope_id, lambda tx: reconcile_task(tx, task_id, expected_version, resolution)
		)

	async def begin_verification(self, lease: TaskLease) -> TaskRecord:
		from axc_agent_engine.plugins.runtime.task_runtime.domain.verification import begin_verification

		self.check_scope(lease)
		return await self.store.transact(self.scope_id, lambda tx: begin_verification(tx, lease))

	async def finish_verification(self, lease: TaskLease, checks: tuple[VerificationRecord, ...]) -> TaskRecord:
		from axc_agent_engine.plugins.runtime.task_runtime.domain.verification import finish_verification

		self.check_scope(lease)
		snapshots = tuple(
			VerificationRecord.model_validate_json(check.model_dump_json(warnings=False)) for check in checks
		)
		return await self.store.transact(self.scope_id, lambda tx: finish_verification(tx, lease, snapshots))


def _check_submission(tx: TaskTransaction, contract: TaskContract, key: str) -> TaskRecord | None:
	previous = tx.submission(key)
	if previous is not None:
		if previous[1] != contract.digest:
			raise TaskConflictError(
				TaskErrorCode.IDEMPOTENCY_CONFLICT, "Idempotency key belongs to a different contract"
			)
		return tx.task(previous[0])
	for existing in tx.tasks():
		if existing.contract.task_id != contract.task_id:
			continue
		if existing.contract.digest != contract.digest:
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Submitted task contracts are immutable")
		raise TaskConflictError(TaskErrorCode.REVISION_CONFLICT, "Task state version conflict")
	check_requirements(tx, contract)
	check_parent(tx, contract)
	for task_id in contract.dependencies:
		tx.task(task_id)
	return None


def _submit(tx: TaskTransaction, contract: TaskContract, key: str) -> TaskRecord:
	if previous := _check_submission(tx, contract, key):
		return previous
	dependencies = [tx.task(task_id) for task_id in contract.dependencies]
	ready = all(item.status == TaskStatus.ACCEPTED for item in dependencies)
	record = TaskRecord(
		contract=contract,
		status=TaskStatus.READY if ready else TaskStatus.BLOCKED,
		reason="submitted" if ready else "dependencies_pending",
	)
	tx.save_task(record)
	tx.save_submission(key, contract.task_id, contract.digest)
	return record


def _check_version(record: TaskRecord, expected_version: int) -> None:
	if type(expected_version) is not int or record.state_version != expected_version:
		raise TaskConflictError(TaskErrorCode.REVISION_CONFLICT, f"Task {record.contract.task_id} changed concurrently")


def _require_dependencies(tx: TaskTransaction, contract: TaskContract) -> None:
	for task_id in contract.dependencies:
		dependency = tx.task(task_id)
		if dependency.status != TaskStatus.ACCEPTED:
			raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "Required dependencies are not accepted")
		check_requirements(tx, dependency.contract)


def validate_result(tx: TaskTransaction, lease: TaskLease, result: TaskResult) -> TaskRecord:
	record = owned_task(tx, lease)
	check_requirements(tx, record.contract)
	check_ancestors(tx, record.contract)
	if (result.task_id, result.attempt_id, result.contract_hash) != (
		lease.task_id,
		lease.attempt_id,
		record.contract.digest,
	):
		raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Result belongs to another task, attempt or contract")
	if record.attempts[-1].manifest is None:
		raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Execution context was not recorded")
	unsettled = [effect for effect in record.attempts[-1].effects if effect.status != "known"]
	if unsettled:
		detail = "; ".join(f"{effect.tool_name} [{effect.effect_id}]: {effect.status}" for effect in unsettled)
		raise TaskHostActionRequiredError(
			TaskErrorCode.OUTCOME_UNKNOWN,
			f"Unsettled tool writes prevent result submission: {detail}. "
			"Reconciliation is required; a superior task must inspect and verify effects with read-only tools, "
			"then use reconcile_task. Never repeat writes or assume wait_task settles them.",
		)
	expected = {ref.requirement_id for ref in record.contract.requirements}
	if set(result.completed_requirements) | set(result.unfulfilled_requirements) != expected:
		raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Result must account for every requirement")
	if any(ref.scope_id != lease.scope_id for ref in result.artifacts):
		raise InvalidTaskError(TaskErrorCode.FORBIDDEN, "Result artifact belongs to another scope")
	_require_artifact_authority(tx, record, result)
	validate_output(result.output, record.contract.output_schema)
	return record


def _submit_result(tx: TaskTransaction, lease: TaskLease, result: TaskResult) -> TaskRecord:
	from axc_agent_engine.plugins.runtime.task_runtime.models import AttemptStatus

	record = validate_result(tx, lease, result)
	attempt = record.attempts[-1].model_copy(update={"result": result, "status": AttemptStatus.FINISHED})
	updated = transition(replace_attempt(record, attempt), TaskStatus.SUBMITTED, "result_submitted")
	tx.save_task(updated)
	return updated


def _require_artifact_authority(tx: TaskTransaction, record: TaskRecord, result: TaskResult) -> None:
	allowed = set(record.contract.inputs)
	for item in tx.tasks():
		child = item.contract.parent_task_id == record.contract.task_id
		child = child and item.contract.parent_attempt_id == result.attempt_id
		if (child or item.contract.task_id in record.contract.dependencies) and item.status == TaskStatus.ACCEPTED:
			accepted = item.attempts[-1].result
			assert accepted is not None
			allowed.update(accepted.artifacts)
	for ref in result.artifacts:
		owned = (ref.producer_task_id, ref.producer_attempt_id) == (result.task_id, result.attempt_id)
		if not owned and ref not in allowed:
			raise InvalidTaskError(TaskErrorCode.FORBIDDEN, "Result artifact is outside inherited authority")


def _query_tasks(tx: TaskTransaction, query: TaskQuery) -> TaskPage:
	items: list[TaskRecord] = []
	after = query.after
	while page := tx.select_tasks(tuple(query.statuses), after):
		for record in page:
			contract = record.contract
			if query.parent_task_id is not None and contract.parent_task_id != query.parent_task_id:
				continue
			if query.roots_only and contract.parent_task_id is not None:
				continue
			if query.agent_name is not None and contract.agent_name != query.agent_name:
				continue
			if len(items) == query.limit:
				return TaskPage(items=tuple(items), next_cursor=items[-1].contract.task_id)
			items.append(record)
		after = page[-1].contract.task_id
	return TaskPage(items=tuple(items))

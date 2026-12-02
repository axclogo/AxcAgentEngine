"""Shared record encoding inside host storage transactions. 宿主存储事务内共用的记录编解码。"""

import uuid
from typing import Protocol
from urllib.parse import quote

from axc_agent_engine.plugins.runtime.task_runtime.errors import (
	InvalidTaskError,
	TaskConflictError,
	TaskErrorCode,
	TaskNotFoundError,
)
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	RequirementRevision,
	TaskEffect,
	TaskEvent,
	TaskRecord,
	ToolObservation,
)
from axc_agent_engine.plugins.runtime.task_runtime.schema import canonical_json


class RecordTable(Protocol):
	def read(self, key: str) -> str | None: ...
	def write(self, key: str, value: str) -> None: ...
	def scan(self, prefix: str, after: str = "") -> list[str]: ...
	def select_tasks(self, statuses: tuple[str, ...], after: str, limit: int) -> list[str]: ...


class RecordTransaction:
	def __init__(self, table: RecordTable, scope_id: str, now: float) -> None:
		self._table = table
		self.scope_id = scope_id
		self.now = now

	def requirement(self, requirement_id: str, revision: int | None = None) -> RequirementRevision:
		key = f"requirement/{requirement_id}/{revision if revision is not None else 'latest'}"
		return RequirementRevision.model_validate_json(self._read(key))

	def put_requirement(self, requirement: RequirementRevision) -> None:
		self._assert_scope(requirement.scope_id)
		key = f"requirement/{requirement.requirement_id}/{requirement.revision}"
		if self._table.read(key) is not None:
			raise TaskConflictError(TaskErrorCode.REVISION_CONFLICT, "Requirement revision already exists")
		self._table.write(key, requirement.model_dump_json())
		self._table.write(f"requirement/{requirement.requirement_id}/latest", requirement.model_dump_json())

	def task(self, task_id: str) -> TaskRecord:
		return TaskRecord.model_validate_json(self._read(f"task/{task_id}"))

	def tasks(self) -> list[TaskRecord]:
		return [TaskRecord.model_validate_json(value) for value in self._table.scan("task/")]

	def select_tasks(self, statuses: tuple[str, ...], after: str = "", limit: int = 100) -> list[TaskRecord]:
		if not statuses or type(limit) is not int or not 1 <= limit <= 1000:
			raise ValueError("Task queries require statuses and a limit from 1 to 1000")
		return [TaskRecord.model_validate_json(value) for value in self._table.select_tasks(statuses, after, limit)]

	def save_task(self, record: TaskRecord) -> None:
		self._assert_scope(record.contract.scope_id)
		key = f"task/{record.contract.task_id}"
		previous = self._table.read(key)
		original = None
		if previous is not None:
			original = TaskRecord.model_validate_json(previous)
			if original.contract.digest != record.contract.digest:
				raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Submitted task contracts are immutable")
			_validate_submissions(original, record)
			if original.status != record.status:
				from axc_agent_engine.plugins.runtime.task_runtime.domain.state import transition

				transition(original, record.status, record.reason)
		expected = TaskRecord.model_validate_json(previous).state_version + 1 if previous is not None else 1
		if record.state_version != expected:
			raise TaskConflictError(TaskErrorCode.REVISION_CONFLICT, "Task state version conflict")
		run_changed = record.reconciliation_runs and (
			original is None or original.reconciliation_runs != record.reconciliation_runs
		)
		event = TaskEvent(
			reconciliation_run_id=record.reconciliation_runs[-1].run_id if run_changed else None,
			event_id=uuid.uuid4().hex,
			task_id=record.contract.task_id,
			sequence=record.state_version,
			state_version=record.state_version,
			status=record.status,
			reason=record.reason,
			created_at=self.now,
		)
		self._table.write(key, record.model_dump_json())
		self._table.write(f"event/{record.contract.task_id}/{event.sequence:020d}", event.model_dump_json())

	def events(self, task_id: str, after: int = 0) -> list[TaskEvent]:
		self.task(task_id)
		return [
			event
			for value in self._table.scan(f"event/{task_id}/", f"event/{task_id}/{after:020d}")
			if (event := TaskEvent.model_validate_json(value)).sequence > after
		]

	def read_observations(self, task_id: str, attempt_id: str) -> tuple[ToolObservation, ...]:
		self.task(task_id)
		return tuple(
			ToolObservation.model_validate_json(value) for value in self._table.scan(f"read/{task_id}/{attempt_id}/")
		)

	def save_read_observation(self, task_id: str, attempt_id: str, observation: ToolObservation) -> None:
		record = self.task(task_id)
		identities = {attempt.attempt_id for attempt in record.attempts} | {
			run.run_id for run in record.reconciliation_runs
		}
		if attempt_id not in identities:
			raise TaskConflictError(TaskErrorCode.OWNERSHIP_CONFLICT, "Read evidence has no execution identity")
		key = f"read/{task_id}/{attempt_id}/{quote(observation.tool_call_id, safe='')}"
		if previous := self._table.read(key):
			_validate_observation(ToolObservation.model_validate_json(previous), observation)
		self._table.write(key, ToolObservation.model_validate_json(observation.model_dump_json()).model_dump_json())

	def submission(self, key: str) -> tuple[str, str] | None:
		import json

		value = self._table.read(f"submission/{key}")
		if value is None:
			return None
		task_id, digest = json.loads(value)
		return task_id, digest

	def save_submission(self, key: str, task_id: str, digest: str) -> None:
		self._table.write(f"submission/{key}", canonical_json([task_id, digest]))

	def _read(self, key: str) -> str:
		value = self._table.read(key)
		if value is None:
			raise TaskNotFoundError(TaskErrorCode.MISSING_REFERENCE, f"Missing task resource: {key}")
		return value

	def _assert_scope(self, scope_id: str) -> None:
		if self.scope_id != scope_id:
			raise InvalidTaskError(TaskErrorCode.FORBIDDEN, "Resource belongs to another scope")


def _validate_submissions(original: TaskRecord, updated: TaskRecord) -> None:
	"""Disposition evidence and accepted proposals are append-only. 处置证据与已提交提案只能追加。"""
	_validate_reconciliation_runs(original, updated)
	by_id = {attempt.attempt_id: attempt for attempt in updated.attempts}
	for previous in original.attempts:
		current = by_id.get(previous.attempt_id)
		if current is None:
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Attempt history cannot be removed")
		_validate_effects(previous.effects, current.effects)
		if current.branch_replacements[: len(previous.branch_replacements)] != previous.branch_replacements:
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Branch dispositions are immutable")
		if previous.proposed_result is not None and previous.proposed_result != current.proposed_result:
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Submitted proposal is immutable")
		if previous.reconciliation is not None and previous.reconciliation != current.reconciliation:
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Reconciliation evidence is immutable")
		if current.result_submissions < previous.result_submissions:
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Result submission count cannot decrease")


def _validate_observation(old: ToolObservation, new: ToolObservation) -> None:
	mutable = {"success", "result", "summary"} if old.success is None else set()
	if old.model_dump(exclude=mutable) != new.model_dump(exclude=mutable):
		raise InvalidTaskError(
			TaskErrorCode.INVALID_CONTRACT, "Read evidence identity and completed results are immutable"
		)


def _validate_reconciliation_runs(original: TaskRecord, updated: TaskRecord) -> None:
	if len(updated.reconciliation_runs) < len(original.reconciliation_runs):
		raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Reconciliation run history cannot be removed")
	for old, new in zip(original.reconciliation_runs, updated.reconciliation_runs):
		if old.status != "running" and old != new:
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Finished reconciliation runs are immutable")
		mutable = {"status", "error"}
		if old.model_dump(exclude=mutable) != new.model_dump(exclude=mutable):
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Reconciliation run identity is immutable")


def _validate_effects(previous: tuple[TaskEffect, ...], current: tuple[TaskEffect, ...]) -> None:
	if len(current) < len(previous):
		raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Write intents cannot be removed")
	for old, new in zip(previous, current):
		mutable = {"status", "partial_result", "boundary"} if old.status == "in_flight" else set()
		if old.model_dump(exclude=mutable) != new.model_dump(exclude=mutable):
			raise InvalidTaskError(
				TaskErrorCode.INVALID_CONTRACT, "Write intent identity and settled outputs are immutable"
			)

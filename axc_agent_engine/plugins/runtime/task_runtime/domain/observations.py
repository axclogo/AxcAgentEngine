"""Persist read evidence at the actual tool boundary. 在真实工具调用边界持久化只读证据。"""

from typing import TYPE_CHECKING

from axc_agent_engine.plugins.runtime.task_runtime.domain.reconciliation import blocked_version
from axc_agent_engine.plugins.runtime.task_runtime.errors import (
	CorrectableTaskError,
	TaskConflictError,
	TaskErrorCode,
)
from axc_agent_engine.plugins.runtime.task_runtime.models import TaskRecord, TaskStatus, ToolObservation
from axc_agent_engine.plugins.runtime.task_runtime.ports import TaskTransaction

if TYPE_CHECKING:
	from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import TaskBinding


def observations(tx: TaskTransaction, binding: "TaskBinding") -> tuple[ToolObservation, ...]:
	return tx.read_observations(binding.lease.task_id, binding.reconciliation_run_id or binding.lease.attempt_id)


def start_read(tx: TaskTransaction, binding: "TaskBinding", call: tuple[str, str, dict]) -> None:
	record = binding.authority(tx)
	call_id, name, arguments = call
	items = observations(tx, binding)
	if any(item.tool_call_id == call_id for item in items):
		raise CorrectableTaskError("Read tool_call_id was already used in this attempt")
	versions = {
		item.contract.task_id: blocked_version(tx, item)
		for item in subtree_records(tx, record.contract.task_id)
		if item.status == TaskStatus.BLOCKED
	}
	item = ToolObservation(
		tool_call_id=call_id,
		tool_name=name,
		arguments=arguments,
		started_at=tx.now,
		blocked_versions=versions,
	)
	tx.save_read_observation(binding.lease.task_id, binding.reconciliation_run_id or binding.lease.attempt_id, item)


def finish_read(
	tx: TaskTransaction, binding: "TaskBinding", call_id: str, result: tuple[bool, dict | None, str]
) -> ToolObservation:
	binding.authority(tx)
	items = list(observations(tx, binding))
	indexes = [index for index, item in enumerate(items) if item.tool_call_id == call_id]
	if not indexes or items[indexes[0]].success is not None:
		raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "Read observation is missing or already completed")
	index = indexes[0]
	success, output, summary = result
	items[index] = items[index].model_copy(update={"success": success, "result": output, "summary": summary})
	tx.save_read_observation(
		binding.lease.task_id, binding.reconciliation_run_id or binding.lease.attempt_id, items[index]
	)
	return items[index]


def subtree_records(tx: TaskTransaction, task_id: str) -> list[TaskRecord]:
	records, ids = tx.tasks(), {task_id}
	while True:
		expanded = ids | {item.contract.task_id for item in records if item.contract.parent_task_id in ids}
		if expanded == ids:
			return [item for item in records if item.contract.task_id in ids]
		ids = expanded

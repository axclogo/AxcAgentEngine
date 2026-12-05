"""One fenced read-only root run per blocked transition. 每次阻塞仅启动一次受隔离的根任务只读核对。"""

import asyncio
import sys
import uuid
from collections.abc import Awaitable, Callable

from axc_agent_engine.extensions.errors import ExecutionTimeoutError
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import TaskBinding, bind_task
from axc_agent_engine.plugins.runtime.task_runtime.domain.model_context import task_observation
from axc_agent_engine.plugins.runtime.task_runtime.domain.reconciliation import blocked_version, unknown_writes
from axc_agent_engine.plugins.runtime.task_runtime.domain.service import TaskService
from axc_agent_engine.plugins.runtime.task_runtime.errors import InvalidTaskError, TaskErrorCode
from axc_agent_engine.plugins.runtime.task_runtime.models import ReconciliationRun, TaskLease, TaskRecord, TaskStatus
from axc_agent_engine.plugins.runtime.task_runtime.ports import TaskTransaction, WorkspaceHandle
from axc_agent_engine.plugins.runtime.task_runtime.schema import canonical_json

RECONCILIATION_PROMPT_PREFIX = (
	"Investigate the blocked root task using only read-only tools. "
	"Do not execute or repeat writes. Use successful observations collected in this run as evidence, "
	"then call reconcile_task with the exact current state_version and every unknown effect. "
	"Never guess external outcomes. Applied or partial effects require stop_with_known_effects.\n"
)
ReconciliationExecutor = Callable[[TaskBinding], Awaitable[None]]


def start_run(tx: TaskTransaction, task_id: str, worker_id: str) -> TaskRecord | None:
	record = tx.task(task_id)
	if record.contract.parent_task_id is not None or record.cancellation_requested or not unknown_writes(record):
		return None
	version = blocked_version(tx, record)
	if any(run.blocked_version == version for run in record.reconciliation_runs):
		run = record.reconciliation_runs[-1]
		if run.status == "running" and run.expires_at <= tx.now:
			finish_run(tx, task_id, run.run_id, "reconciliation_run_expired")
		return None
	run = ReconciliationRun(
		run_id=uuid.uuid4().hex,
		attempt_id=record.attempts[-1].attempt_id,
		blocked_version=version,
		worker_id=worker_id,
		started_at=tx.now,
		expires_at=tx.now + record.contract.policy.execution_timeout_seconds,
	)
	updated = record.model_copy(
		update={
			"reconciliation_runs": (*record.reconciliation_runs, run),
			"state_version": record.state_version + 1,
			"reason": "reconciliation_run_started",
		}
	)
	tx.save_task(updated)
	return updated


def finish_run(tx: TaskTransaction, task_id: str, run_id: str, error: str) -> TaskRecord:
	record = tx.task(task_id)
	run = record.reconciliation_runs[-1]
	if run.run_id != run_id or run.status != "running":
		return record
	run = run.model_copy(update={"status": "no_conclusion", "error": error})
	changes = {
		"reconciliation_runs": (*record.reconciliation_runs[:-1], run),
		"state_version": record.state_version + 1,
	}
	if record.status == TaskStatus.BLOCKED:
		changes["reason"] = "核对运行未给出结论"
	updated = record.model_copy(update=changes)
	tx.save_task(updated)
	return updated


class RootReconciler:
	def __init__(self, service: TaskService, worker_id: str, execute: ReconciliationExecutor) -> None:
		self.service, self.worker_id, self.execute = service, worker_id, execute
		self._runs: dict[str, asyncio.Task] = {}

	async def run(self, record: TaskRecord) -> TaskRecord:
		started = await self.service.store.transact(
			self.service.scope_id, lambda tx: start_run(tx, record.contract.task_id, self.worker_id)
		)
		if started is None:
			return await self.service.get(record.contract.task_id)
		operation = asyncio.create_task(self._execute_started(started))
		self._runs[record.contract.task_id] = operation
		try:
			return await operation
		finally:
			self._runs.pop(record.contract.task_id, None)

	async def close(self) -> None:
		runs = tuple(self._runs.values())
		for run in runs:
			run.cancel()
		results = await asyncio.gather(*runs, return_exceptions=True)
		for result in results:
			if isinstance(result, Exception):
				raise result

	async def _execute_started(self, started: TaskRecord) -> TaskRecord:
		record = started
		run = started.reconciliation_runs[-1]
		try:
			binding = self._binding(started)
			deadline = asyncio.timeout(started.contract.policy.execution_timeout_seconds)
			with bind_task(binding):
				async with deadline:
					try:
						await self.execute(binding)
					except asyncio.CancelledError as exc:
						if deadline.expired():
							raise ExecutionTimeoutError(
								f"Task {record.contract.task_id} reconciliation timed out"
							) from exc
						raise
				if deadline.expired():
					raise ExecutionTimeoutError(f"Task {record.contract.task_id} reconciliation timed out")
		finally:
			failure = sys.exception()
			error = (str(failure) or type(failure).__name__) if failure is not None else ""
			await self.service.store.transact(
				self.service.scope_id, lambda tx: finish_run(tx, record.contract.task_id, run.run_id, error)
			)
		return await self.service.get(record.contract.task_id)

	def _binding(self, record: TaskRecord) -> TaskBinding:
		run = record.reconciliation_runs[-1]
		attempt = record.attempts[-1]
		prompt = RECONCILIATION_PROMPT_PREFIX + canonical_json(
			{
				"task": task_observation(record),
				"reconciliation_run_id": run.run_id,
				"current_version_source": (
					"Use state_version from the newest successful read observation receipt; the task snapshot is initial."
				),
				"requirements": [item.model_dump(mode="json") for item in attempt.manifest.requirements]
				if attempt.manifest
				else [],
			}
		)
		if len(prompt.encode("utf-8")) > record.contract.policy.required_input_bytes:
			raise InvalidTaskError(
				TaskErrorCode.REQUIRED_INPUT_OVERFLOW, "Required reconciliation context exceeds byte budget"
			)
		lease = TaskLease(
			scope_id=self.service.scope_id,
			task_id=record.contract.task_id,
			attempt_id=attempt.attempt_id,
			worker_id=self.worker_id,
			fence=attempt.fence,
		)
		workspace = None
		if attempt.workspace is not None:
			workspace = WorkspaceHandle(attempt.workspace.root, attempt.workspace.base_revision, lease)
		return TaskBinding(
			record.contract, lease, self.service, prompt, workspace=workspace, reconciliation_run_id=run.run_id
		)

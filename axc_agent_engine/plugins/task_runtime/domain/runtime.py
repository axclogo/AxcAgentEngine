"""Host-driven durable task execution and independent verification. 宿主驱动的持久任务执行和独立验收。"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass

from pydantic import ValidationError

from axc_agent_engine.plugin_support.concurrency import ExecutionLimiter
from axc_agent_engine.plugin_support.execution_slots import suspend_execution_slots
from axc_agent_engine.plugins.task_runtime.contracts import DelegationPort
from axc_agent_engine.plugins.task_runtime.domain.binding import TaskBinding, bind_task
from axc_agent_engine.plugins.task_runtime.domain.context import ContextBuilder, check_artifact_budget
from axc_agent_engine.plugins.task_runtime.domain.execution import (
	TaskExecution,
	TaskExecutionCancelled,
	TaskExecutionFailed,
	TaskExecutor,
)
from axc_agent_engine.plugins.task_runtime.domain.execution_scope import execution_scope, task_execution_scope
from axc_agent_engine.plugins.task_runtime.domain.reconciliation_run import ReconciliationExecutor, RootReconciler
from axc_agent_engine.plugins.task_runtime.domain.requirements import RequirementService
from axc_agent_engine.plugins.task_runtime.domain.service import TaskService
from axc_agent_engine.plugins.task_runtime.domain.state import TERMINAL_STATUSES
from axc_agent_engine.plugins.task_runtime.errors import TaskError, TaskErrorCode
from axc_agent_engine.plugins.task_runtime.models import (
	ArtifactRef,
	SettlementStatus,
	TaskContract,
	TaskEvent,
	TaskLease,
	TaskRecord,
	TaskStatus,
	TaskSubmission,
	VerificationRecord,
	WorkspaceRecord,
)
from axc_agent_engine.plugins.task_runtime.ports import WorkspaceHandle
from axc_agent_engine.plugins.task_runtime.resources import TaskResources
from axc_agent_engine.plugins.task_runtime.verification import VerificationInput

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _TaskFailure:
	"""A failed attempt is observable without treating it as successful execution. 可观测失败尝试，不把它当作执行成功。"""

	record: TaskRecord
	error: Exception


def _execution_result(outcome: TaskRecord | _TaskFailure) -> TaskRecord:
	if isinstance(outcome, _TaskFailure):
		raise outcome.error
	return outcome


class TaskRuntime:
	def __init__(
		self,
		resources: TaskResources,
		executor: TaskExecutor,
		reconciliation_executor: ReconciliationExecutor | None = None,
	) -> None:
		if resources.store is None or resources.artifacts is None or resources.verifiers is None:
			raise ValueError("Task runtime requires explicit store, artifacts and verifiers")
		if type(resources.max_concurrent) is not int or resources.max_concurrent < 1:
			raise ValueError("max_concurrent must be positive")
		self.resources = resources
		self.service = TaskService(resources.store, resources.scope_id)
		self.requirements = RequirementService(resources.store, resources.scope_id)
		self._executor = executor
		self._context = ContextBuilder(resources.store, resources.artifacts)
		self._worker_id = resources.worker_id or uuid.uuid4().hex
		self._reconciler = (
			RootReconciler(self.service, self._worker_id, reconciliation_executor) if reconciliation_executor else None
		)
		self._slots = ExecutionLimiter(resources.max_concurrent, name="task")
		self._running: dict[str, asyncio.Task[TaskRecord | _TaskFailure]] = {}
		self._closed = False

	def delegation_access(self, allowed: frozenset[str], denied: frozenset[str]) -> DelegationPort:
		from axc_agent_engine.plugins.task_runtime.domain.delegation import TaskAccess

		return TaskAccess(self, allowed, denied)

	async def submit(self, contract: TaskContract, idempotency_key: str) -> TaskRecord:
		self._require_open()
		await self.validate_resources(contract)
		return await self.service.submit(contract, idempotency_key)

	async def validate_submission(self, contract: TaskContract, idempotency_key: str) -> None:
		"""Check resources and authority without creating a task. 在不创建任务的前提下检查资源与权限。"""
		self._require_open()
		await self.validate_resources(contract)
		await self.service.validate_submission(contract, idempotency_key)

	async def validate_resources(self, contract: TaskContract) -> None:
		self._executor.require_agent(contract.agent_name)
		if contract.workspace is not None and self.resources.workspaces is None:
			raise ValueError("Task workspace requires an explicitly injected WorkspaceProvider")
		for check in contract.checks:
			self.resources.verifiers.validate_check(check)
		check_artifact_budget(contract.inputs, contract.policy.required_input_bytes)
		for ref in contract.inputs:
			await self.resources.artifacts.read(ref)

	async def submit_many(self, submissions: tuple[TaskSubmission, ...]) -> list[TaskRecord]:
		self._require_open()
		for item in submissions:
			await self.validate_resources(item.contract)
		return await self.service.submit_many(submissions)

	async def execute_many(self, task_ids: tuple[str, ...]) -> list[TaskRecord]:
		return list(await asyncio.gather(*(self.execute(task_id) for task_id in task_ids)))

	async def serve(self, poll_interval: float = 0.1) -> None:
		"""The durable READY rows are the work queue. 持久 READY 记录就是待执行队列。"""
		if not 0 < poll_interval <= 60:
			raise ValueError("poll_interval must be between 0 and 60 seconds")
		self._require_open()
		workers: set[asyncio.Task[TaskRecord | _TaskFailure]] = set()
		try:
			while not self._closed:
				await self.recover()
				if self._closed:
					break
				async for record in self.service.iter_tasks(("ready", "blocked")):
					if self._closed:
						break
					if len(workers) >= self.resources.max_concurrent * 2:
						break
					ready = record.status == TaskStatus.READY or record.reason == "dependencies_pending"
					if ready and not record.cancellation_requested:
						workers.add(self._start(record.contract.task_id))
				if not workers:
					await asyncio.sleep(poll_interval)
					continue
				done, _ = await asyncio.wait(workers, timeout=poll_interval)
				for worker in done:
					workers.remove(worker)
					_execution_result(await worker)
		finally:
			for worker in workers:
				worker.cancel()
			await asyncio.gather(*workers, return_exceptions=True)

	async def wait(self, task_id: str, timeout_seconds: float = 60) -> TaskRecord:
		if not 0 < timeout_seconds <= 86400:
			raise ValueError("timeout_seconds must be between 0 and 86400 seconds")
		self._require_open()
		scope = execution_scope()
		if scope is not None:
			await self._check_wait(scope.task_id, task_id)
		deadline = asyncio.get_running_loop().time() + timeout_seconds
		async with suspend_execution_slots():
			while True:
				record = await self.get(task_id)
				remaining = deadline - asyncio.get_running_loop().time()
				if record.status in TERMINAL_STATUSES or remaining <= 0:
					return record
				if record.status == TaskStatus.BLOCKED and record.reason != "dependencies_pending":
					return record
				if record.status == TaskStatus.READY or record.reason == "dependencies_pending":
					try:
						outcome = await asyncio.wait_for(asyncio.shield(self._start(task_id)), remaining)
					except TimeoutError:
						return await self.get(task_id)
					if isinstance(outcome, _TaskFailure):
						return outcome.record
					if outcome.status == TaskStatus.BLOCKED:
						return outcome
					if outcome.status != TaskStatus.READY:
						await asyncio.sleep(min(0.05, max(0, deadline - asyncio.get_running_loop().time())))
				else:
					await asyncio.sleep(min(0.05, remaining))

	async def get(self, task_id: str) -> TaskRecord:
		return await self.service.get(task_id)

	async def release_workspace(self, task_id: str, attempt_id: str) -> WorkspaceRecord:
		"""Release a finished attempt using durable identity, including after restart. 依据持久身份回收已结束尝试，支持重启后调用。"""
		from axc_agent_engine.plugins.task_runtime.domain.workspace_lifecycle import finish_release, reserve_release

		self._require_open()
		provider = self.resources.workspaces
		if provider is None:
			raise ValueError("Workspace provider is missing")
		if task_id in self._running and not self._running[task_id].done():
			record = await self.get(task_id)
			if not record.attempts or record.attempts[-1].attempt_id == attempt_id:
				raise TaskError(TaskErrorCode.INVALID_TRANSITION, "Cannot release workspace while task is executing")
		handle = await self.resources.store.transact(
			self.resources.scope_id, lambda tx: reserve_release(tx, task_id, attempt_id)
		)
		await provider.release(handle)
		return await self.resources.store.transact(self.resources.scope_id, lambda tx: finish_release(tx, handle))

	async def publish_artifact(self, lease: TaskLease, payload: bytes, media_type: str) -> ArtifactRef:
		from axc_agent_engine.plugins.task_runtime.domain.artifacts import artifact_reference

		self._require_open()
		self.service.check_scope(lease)
		record = await self.get(lease.task_id)
		await TaskBinding(record.contract, lease, self.service, "").guard()
		ref = artifact_reference(lease, payload, media_type)
		await self.resources.artifacts.put(ref, payload)
		return ref

	async def events(self, task_id: str, after_sequence: int = 0) -> list[TaskEvent]:
		return await self.service.events(task_id, after_sequence)

	async def execute(self, task_id: str) -> TaskRecord:
		self._require_open()
		scope = execution_scope()
		if scope is not None:
			await self._check_wait(scope.task_id, task_id)
		async with suspend_execution_slots():
			worker = self._start(task_id)
			return _execution_result(await asyncio.shield(worker))

	def _start(self, task_id: str) -> asyncio.Task[TaskRecord | _TaskFailure]:
		self._require_open()
		worker = self._running.get(task_id)
		if worker is None:
			worker = asyncio.create_task(self._drive(task_id))
			self._running[task_id] = worker
			worker.add_done_callback(lambda done: self._finished(task_id, done))
		return worker

	def _finished(self, task_id: str, worker: asyncio.Task[TaskRecord | _TaskFailure]) -> None:
		if self._running.get(task_id) is worker:
			del self._running[task_id]
		if not worker.cancelled():
			error = worker.exception()
			if error is None and isinstance(outcome := worker.result(), _TaskFailure):
				error = outcome.error
			if error is not None:
				logger.error("Task %s failed: %s", task_id, error)

	async def _check_wait(self, parent_id: str, task_id: str) -> None:
		child = await self.get(task_id)
		while child.contract.parent_task_id is not None:
			if child.contract.parent_task_id == parent_id:
				return
			child = await self.get(child.contract.parent_task_id)
		raise TaskError(TaskErrorCode.DEPENDENCY_CYCLE, "An executing task may only wait on its descendants")

	async def _drive(self, task_id: str) -> TaskRecord | _TaskFailure:
		with task_execution_scope(task_id), bind_task(None):
			record = await self._prepare_dependencies(task_id)
			if record.status in TERMINAL_STATUSES or record.status == TaskStatus.BLOCKED:
				return await self._reconcile_root(record)
			async with self._slots.slot():
				record = await self.service.get(task_id)
				if record.status != TaskStatus.READY:
					return record
				lease = await self._acquire_claim(record)
				if lease is None:
					return await self.get(task_id)
				outcome = await self._owned_outcome(lease)
				record = outcome.record if isinstance(outcome, _TaskFailure) else outcome
				updated = await self._reconcile_root(record)
				if updated != record:
					return updated
				return outcome

	async def _reconcile_root(self, record: TaskRecord) -> TaskRecord:
		if self._reconciler is None or self._closed or record.status != TaskStatus.BLOCKED:
			return record
		return await self._reconciler.run(record)

	async def _owned_outcome(self, lease: TaskLease) -> TaskRecord | _TaskFailure:
		try:
			return await self._execute_owned(lease)
		except (TaskError, ValidationError, TaskExecutionFailed) as exc:
			record = await self.get(lease.task_id)
			attempt = record.attempts[-1]
			if (
				record.status in {TaskStatus.BLOCKED, TaskStatus.FAILED}
				and attempt.attempt_id == lease.attempt_id
				and attempt.error == str(exc)
			):
				return _TaskFailure(record, exc)
			raise

	async def _acquire_claim(self, record: TaskRecord) -> TaskLease | None:
		"""Join an in-flight claim before acknowledging cancellation. 确认取消前收拢尚未返回的领取事务。"""
		pending = asyncio.create_task(self._claim(record))
		try:
			return await asyncio.shield(pending)
		except asyncio.CancelledError:
			lease = await pending
			if lease is not None:
				current = await self.get(lease.task_id)
				if current.status == TaskStatus.RUNNING:
					await self.service.cancel(lease.task_id, current.state_version, "cancelled_before_execution")
				await self.service.settle(lease, "cancelled_before_execution", SettlementStatus.KNOWN)
			raise

	async def _claim(self, record: TaskRecord) -> TaskLease | None:
		try:
			return await self.service.claim(record.contract.task_id, self._worker_id, record.state_version)
		except TaskError as exc:
			current = await self.get(record.contract.task_id)
			if exc.code == TaskErrorCode.REVISION_CONFLICT and current.state_version > record.state_version:
				return None
			raise

	async def _prepare_dependencies(self, task_id: str) -> TaskRecord:
		record = await self.get(task_id)
		if record.status != TaskStatus.BLOCKED or record.reason != "dependencies_pending":
			return record
		for dependency_id in record.contract.dependencies:
			dependency = await asyncio.shield(self._start(dependency_id))
			if isinstance(dependency, _TaskFailure) or dependency.status != TaskStatus.ACCEPTED:
				return await self.get(task_id)
		current = await self.get(task_id)
		if current.status != TaskStatus.BLOCKED or current.cancellation_requested:
			return current
		try:
			return await self.service.activate(task_id, current.state_version)
		except TaskError as exc:
			latest = await self.get(task_id)
			if exc.code == TaskErrorCode.REVISION_CONFLICT and latest.state_version > current.state_version:
				return latest
			raise

	async def _execute_owned(self, lease: TaskLease) -> TaskRecord:
		operation = asyncio.create_task(self._produce_and_verify(lease))
		monitor = asyncio.create_task(self._monitor(lease))
		try:
			done, _ = await asyncio.wait({operation, monitor}, return_when=asyncio.FIRST_COMPLETED)
			if operation in done:
				return await operation
			if monitor in done:
				await monitor
			return await operation
		except (asyncio.CancelledError, TaskExecutionCancelled):
			await self._stop(operation)
			record = await self.service.get(lease.task_id)
			if record.status in TERMINAL_STATUSES or record.status == TaskStatus.BLOCKED:
				return record
			if record.status == TaskStatus.READY:
				return await self.service.cancel(lease.task_id, record.state_version, "execution_cancelled")
			if record.status in {TaskStatus.RUNNING, TaskStatus.SUBMITTED, TaskStatus.VERIFYING}:
				await self.service.cancel(lease.task_id, record.state_version, "execution_cancelled")
			return await self.service.settle(lease, "cancelled_with_unconfirmed_effects", SettlementStatus.UNKNOWN)
		finally:
			await self._stop(operation)
			await self._stop(monitor)
			await self._record_failed_operation(lease, (operation, monitor))

	async def _record_failed_operation(self, lease: TaskLease, operations: tuple[asyncio.Task, ...]) -> None:
		"""Persist unexpected failures without swallowing their original exceptions. 记录意外失败但不吞掉原始异常。"""
		errors = [task.exception() for task in operations if not task.cancelled() and task.exception() is not None]
		if not errors:
			return
		record = await self.get(lease.task_id)
		if record.status not in {
			TaskStatus.RUNNING,
			TaskStatus.SUBMITTED,
			TaskStatus.VERIFYING,
			TaskStatus.CANCEL_REQUESTED,
		}:
			return
		try:
			await self.service.settle(lease, str(errors[0]), SettlementStatus.UNKNOWN)
		except TaskError as exc:
			if exc.code != TaskErrorCode.OWNERSHIP_CONFLICT:
				raise

	async def _produce_and_verify(self, lease: TaskLease) -> TaskRecord:
		record = await self.service.get(lease.task_id)
		try:
			prepared = await self._context.build(record, lease)
		except (TaskError, OSError) as exc:
			await self.service.settle(lease, str(exc), SettlementStatus.KNOWN)
			raise
		await self.service.attach_context(lease, prepared.manifest)
		workspace = await self._prepare_workspace(record.contract, lease)
		binding = TaskBinding(
			record.contract, lease, self.service, prepared.prompt, workspace, self.resources.artifacts
		)
		with bind_task(binding):
			await binding.guard()
			result = await self._executor.execute(TaskExecution(record, lease, prepared))
		if workspace is not None:
			ref = await self._snapshot_workspace(workspace)
			result = result.model_copy(update={"artifacts": (*result.artifacts, ref)})
		for ref in result.artifacts:
			await self.resources.artifacts.read(ref)
		await self.service.submit_result(lease, result)
		record = await self.service.begin_verification(lease)
		related = tuple(
			item
			for item in await self.service.list_tasks()
			if (
				(item.contract.parent_task_id == lease.task_id and item.contract.parent_attempt_id == lease.attempt_id)
				or item.contract.task_id in record.contract.dependencies
			)
		)
		checks = []
		for check in record.contract.checks:
			verifier = self.resources.verifiers.require(check.verifier_id)
			check_input = VerificationInput(
				record.model_copy(deep=True),
				check.model_copy(deep=True),
				prepared.manifest.requirements,
				self.resources.artifacts,
				tuple(item.model_copy(deep=True) for item in related),
			)
			verification = await verifier(check_input)
			if not isinstance(verification, VerificationRecord):
				raise TypeError("Verifier must return a VerificationRecord")
			for ref in verification.evidence:
				await self.resources.artifacts.read(ref)
			checks.append(verification)
		return await self.service.finish_verification(lease, tuple(checks))

	async def _prepare_workspace(self, contract: TaskContract, lease: TaskLease) -> WorkspaceHandle | None:
		if contract.workspace is None:
			return None
		provider = self.resources.workspaces
		if provider is None:
			raise ValueError("Workspace provider is missing")
		handle = await provider.prepare(contract, lease)
		if handle.lease != lease:
			raise TaskError(TaskErrorCode.OWNERSHIP_CONFLICT, "Workspace belongs to another attempt")
		await self.service.attach_workspace(
			lease,
			WorkspaceRecord(
				root=handle.root,
				base_revision=handle.base_revision,
				contains_effects=handle.contains_effects,
				allowed_paths=handle.allowed_paths,
			),
		)
		if contract.workspace.apply_dependency_patches:
			patches = []
			for task_id in contract.dependencies:
				dependency = await self.get(task_id)
				result = dependency.attempts[-1].result
				assert result is not None
				for ref in result.artifacts:
					if ref.media_type == "text/x-diff":
						patches.append(await self.resources.artifacts.read(ref))
			await provider.integrate(handle, tuple(patches))
		return handle

	async def _snapshot_workspace(self, handle: WorkspaceHandle) -> ArtifactRef:
		from axc_agent_engine.plugins.task_runtime.domain.artifacts import artifact_reference
		from axc_agent_engine.plugins.task_runtime.domain.workspace_lifecycle import attach_patch

		if self.resources.workspaces is None:
			raise ValueError("Workspace provider is missing")
		payload = await self.resources.workspaces.snapshot(handle)
		ref = artifact_reference(handle.lease, payload, "text/x-diff")
		await self.resources.artifacts.put(ref, payload)
		await self.resources.store.transact(handle.lease.scope_id, lambda tx: attach_patch(tx, handle.lease, ref))
		return ref

	async def _monitor(self, lease: TaskLease) -> None:
		record = await self.service.get(lease.task_id)
		interval = min(1.0, record.contract.policy.lease_seconds / 3)
		deadline = asyncio.get_running_loop().time() + record.contract.policy.execution_timeout_seconds
		while True:
			await asyncio.sleep(interval)
			record = await self.service.get(lease.task_id)
			if record.cancellation_requested:
				raise TaskExecutionCancelled(record.reason)
			if asyncio.get_running_loop().time() >= deadline:
				raise TaskExecutionCancelled("task_execution_deadline")
			try:
				await self.service.renew(lease)
			except TaskError as exc:
				if exc.code != TaskErrorCode.INVALID_TRANSITION:
					raise
				current = await self.get(lease.task_id)
				if current.cancellation_requested:
					raise TaskExecutionCancelled(current.reason) from exc
				if current.status == TaskStatus.BLOCKED:
					raise TaskExecutionCancelled(current.reason) from exc
				if current.status not in TERMINAL_STATUSES | {TaskStatus.READY}:
					raise
				await asyncio.Future()  # Let the completed operation return its result. 由完成的操作返回结果。

	async def cancel(self, task_id: str, expected_version: int, reason: str) -> TaskRecord:
		record = await self.service.cancel(task_id, expected_version, reason)
		worker = self._running.get(task_id)
		if worker is not None:
			worker.cancel()
		return record

	async def recover(self) -> list[TaskRecord]:
		recovered = await self.service.recover()
		async for record in self.service.iter_tasks(("blocked",)):
			if record.contract.parent_task_id is None:
				await self._reconcile_root(record)
		return [await self.get(record.contract.task_id) for record in recovered]

	async def resolve(self, task_id: str, expected_version: int, resolution: str) -> TaskRecord:
		return await self.service.resolve(task_id, expected_version, resolution)

	async def close(self) -> None:
		self._closed = True
		workers = tuple(self._running.values())
		for worker in workers:
			worker.cancel()
		results: list[object] = list(await asyncio.gather(*workers, return_exceptions=True))
		if self._reconciler is not None:
			results.extend(await asyncio.gather(self._reconciler.close(), return_exceptions=True))
		self._running.clear()
		for result in results:
			if isinstance(result, Exception):
				raise result
			if isinstance(result, _TaskFailure):
				raise result.error

	def _require_open(self) -> None:
		if self._closed:
			raise RuntimeError("Task runtime is closed")

	@staticmethod
	async def _stop(task: asyncio.Task) -> None:
		if not task.done():
			task.cancel()
		await asyncio.gather(task, return_exceptions=True)

"""Host-driven durable task execution and independent verification. 宿主驱动的持久任务执行和独立验收。"""

from __future__ import annotations

import asyncio
import logging
import math
import uuid
from dataclasses import dataclass

from pydantic import ValidationError

from axc_agent_engine.extensions.errors import ExecutionCancelledError, MissingServiceError
from axc_agent_engine.plugin_support.concurrency import ExecutionLimiter
from axc_agent_engine.plugin_support.execution_slots import suspend_execution_slots
from axc_agent_engine.plugin_support.streams import cancel_and_wait
from axc_agent_engine.plugins.runtime.task_runtime.contracts import DelegationPort
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import TaskBinding, bind_task
from axc_agent_engine.plugins.runtime.task_runtime.domain.context import ContextBuilder, check_artifact_budget
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution import (
	TaskExecution,
	TaskExecutor,
)
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution_scope import execution_scope, task_execution_scope
from axc_agent_engine.plugins.runtime.task_runtime.domain.reconciliation_run import (
	ReconciliationExecutor,
	RootReconciler,
)
from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import RequirementService, requirement_versions
from axc_agent_engine.plugins.runtime.task_runtime.domain.service import TaskService
from axc_agent_engine.plugins.runtime.task_runtime.domain.state import TERMINAL_STATUSES
from axc_agent_engine.plugins.runtime.task_runtime.errors import (
	InvalidTaskError,
	TaskConflictError,
	TaskError,
	TaskErrorCode,
	TaskExecutionError,
	TaskNotFoundError,
	TaskWaitTimeoutError,
)
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	ArtifactRef,
	EffectResolution,
	RequirementCheck,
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
from axc_agent_engine.plugins.runtime.task_runtime.ports import WorkspaceHandle, WorkspaceProvider
from axc_agent_engine.plugins.runtime.task_runtime.resources import TaskResources
from axc_agent_engine.plugins.runtime.task_runtime.verification import VerificationInput

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _TaskFailure:
	"""A failed attempt is observable without treating it as successful execution. 可观测失败尝试，不把它当作执行成功。"""

	record: TaskRecord
	error: Exception
	runtime_failure: bool = False


def _execution_result(outcome: TaskRecord | _TaskFailure | Exception) -> TaskRecord:
	if isinstance(outcome, Exception):
		raise outcome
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
		self.resources = resources
		self.service = TaskService(resources.store, resources.scope_id)
		self.requirements = RequirementService(resources.store, resources.scope_id)
		self._executor = executor
		self._context = ContextBuilder(resources.store, resources.artifacts)
		self._worker_id = uuid.uuid4().hex if resources.worker_id is None else resources.worker_id
		self._reconciler = (
			RootReconciler(self.service, self._worker_id, reconciliation_executor) if reconciliation_executor else None
		)
		self._slots = ExecutionLimiter(resources.max_concurrent, name="task")
		self._running: dict[str, asyncio.Task[TaskRecord | _TaskFailure]] = {}
		self._closed = False

	def delegation_access(self, allowed: frozenset[str], denied: frozenset[str]) -> DelegationPort:
		from axc_agent_engine.plugins.runtime.task_runtime.domain.delegation import TaskAccess

		return TaskAccess(self, allowed, denied)

	async def submit_task(self, contract: TaskContract, idempotency_key: str) -> TaskRecord:
		self._require_open()
		await self._validate_resources(contract)
		return await self.service.submit(contract, idempotency_key)

	async def _validate_submission(self, contract: TaskContract, idempotency_key: str) -> None:
		"""Check resources and authority without creating a task. 在不创建任务的前提下检查资源与权限。"""
		self._require_open()
		await self._validate_resources(contract)
		await self.service.validate_submission(contract, idempotency_key)

	async def _validate_resources(self, contract: TaskContract) -> None:
		await self._executor.require_agent(contract.agent_name)
		if contract.workspace is not None and self.resources.workspaces is None:
			raise MissingServiceError(f"Task {contract.task_id} requires TaskResources.workspaces")
		for check in contract.checks:
			self.resources.verifiers._validate_check(check)
		check_artifact_budget(contract.inputs, contract.policy.required_input_bytes)
		for ref in contract.inputs:
			await self.resources.artifacts.read(ref)

	async def submit_tasks(self, submissions: tuple[TaskSubmission, ...]) -> list[TaskRecord]:
		self._require_open()
		for item in submissions:
			await self._validate_resources(item.contract)
		return await self.service.submit_many(submissions)

	async def execute_tasks(self, task_ids: tuple[str, ...]) -> list[TaskRecord]:
		return list(await asyncio.gather(*(self.execute_task(task_id) for task_id in task_ids)))

	async def run_workers(self, *, poll_interval_seconds: float = 0.1) -> None:
		"""The durable READY rows are the work queue. 持久 READY 记录就是待执行队列。"""
		if type(poll_interval_seconds) not in (int, float) or not 0 < poll_interval_seconds <= 60:
			raise InvalidTaskError(
				TaskErrorCode.INVALID_CONTRACT, "poll_interval_seconds must be between 0 and 60 seconds"
			)
		self._require_open()
		runner = asyncio.current_task()
		workers: set[asyncio.Task[TaskRecord | _TaskFailure]] = set()
		try:
			while not self._closed:
				await self.recover_tasks()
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
					await asyncio.sleep(poll_interval_seconds)
					continue
				done, _ = await asyncio.wait(workers, timeout=poll_interval_seconds)
				for worker in done:
					workers.remove(worker)
					if worker.cancelled() and self._closed and runner is not None and not runner.cancelling():
						continue
					outcome = await worker
					if isinstance(outcome, _TaskFailure) and outcome.runtime_failure:
						raise outcome.error
		finally:
			for worker in workers:
				if not worker.cancelling():
					worker.cancel()
			results = await asyncio.gather(*workers, return_exceptions=True)
			for result in results:
				if isinstance(result, Exception):
					raise result
				if isinstance(result, _TaskFailure) and result.runtime_failure:
					raise result.error

	async def wait_task(self, task_id: str, *, timeout_seconds: float | None = None) -> TaskRecord:
		if timeout_seconds is not None and (
			type(timeout_seconds) not in (int, float)
			or not math.isfinite(timeout_seconds)
			or not 0 < timeout_seconds <= 86400
		):
			raise InvalidTaskError(
				TaskErrorCode.INVALID_CONTRACT, f"Task {task_id}: timeout_seconds must be positive or None"
			)
		self._require_open()
		scope = execution_scope()
		if scope is not None:
			await self._check_wait(scope.task_id, task_id)
		deadline = None if timeout_seconds is None else asyncio.get_running_loop().time() + timeout_seconds
		async with suspend_execution_slots():
			while True:
				record = await self.get_task(task_id)
				if record.status in TERMINAL_STATUSES:
					return record
				if record.status == TaskStatus.BLOCKED and record.reason != "dependencies_pending":
					return record
				remaining = None if deadline is None else deadline - asyncio.get_running_loop().time()
				if remaining is not None and remaining <= 0:
					assert timeout_seconds is not None
					raise TaskWaitTimeoutError(task_id, timeout_seconds)
				if record.status == TaskStatus.READY or record.reason == "dependencies_pending":
					outcome = await self._wait_worker(task_id, remaining, timeout_seconds)
					if isinstance(outcome, _TaskFailure):
						if outcome.runtime_failure or not isinstance(
							outcome.error, (TaskError, ValidationError, TaskExecutionError)
						):
							raise outcome.error
						return outcome.record
					if outcome.status == TaskStatus.BLOCKED:
						return outcome
				await asyncio.sleep(0.05 if remaining is None else min(0.05, remaining))

	async def _wait_worker(
		self, task_id: str, remaining: float | None, timeout_seconds: float | None
	) -> TaskRecord | _TaskFailure:
		deadline = asyncio.timeout(remaining)
		try:
			async with deadline:
				return await asyncio.shield(self._start(task_id))
		except TimeoutError as exc:
			if deadline.expired() and timeout_seconds is not None:
				raise TaskWaitTimeoutError(task_id, timeout_seconds) from exc
			raise

	async def list_tasks(self, query: TaskQuery | None = None) -> TaskPage:
		self._require_open()
		return await self.service.query_tasks(TaskQuery() if query is None else query)

	async def get_task(self, task_id: str) -> TaskRecord:
		return await self.service.get(task_id)

	async def find_task(self, task_id: str) -> TaskRecord | None:
		try:
			return await self.get_task(task_id)
		except TaskNotFoundError:
			return None

	async def check_requirements(self, task_id: str) -> RequirementCheck:
		return await self.resources.store.read(self.resources.scope_id, lambda tx: requirement_versions(tx, task_id))

	async def release_workspace(self, task_id: str, *, attempt_id: str) -> WorkspaceRecord:
		"""Release a finished attempt using durable identity, including after restart. 依据持久身份回收已结束尝试，支持重启后调用。"""
		from axc_agent_engine.plugins.runtime.task_runtime.domain.workspace_lifecycle import (
			finish_release,
			reserve_release,
		)

		self._require_open()
		provider = self.resources.workspaces
		if provider is None:
			raise MissingServiceError("Task workspace operation requires TaskResources.workspaces")
		if task_id in self._running and not self._running[task_id].done():
			record = await self.get_task(task_id)
			if not record.attempts or record.attempts[-1].attempt_id == attempt_id:
				raise TaskConflictError(
					TaskErrorCode.INVALID_TRANSITION, "Cannot release workspace while task is executing"
				)
		handle = await self.resources.store.transact(
			self.resources.scope_id, lambda tx: reserve_release(tx, task_id, attempt_id)
		)
		await provider.release(handle)
		return await self.resources.store.transact(self.resources.scope_id, lambda tx: finish_release(tx, handle))

	async def publish_artifact(self, lease: TaskLease, payload: bytes, media_type: str) -> ArtifactRef:
		from axc_agent_engine.plugins.runtime.task_runtime.domain.artifacts import artifact_reference

		self._require_open()
		self.service.check_scope(lease)
		record = await self.get_task(lease.task_id)
		await TaskBinding(record.contract, lease, self.service, "").guard()
		ref = artifact_reference(lease, payload, media_type)
		await self.resources.artifacts.put(ref, payload)
		return ref

	async def get_task_events(self, task_id: str, *, after_sequence: int = 0) -> list[TaskEvent]:
		return await self.service.events(task_id, after_sequence)

	async def execute_task(self, task_id: str) -> TaskRecord:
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
		child = await self.get_task(task_id)
		while child.contract.parent_task_id is not None:
			if child.contract.parent_task_id == parent_id:
				return
			child = await self.get_task(child.contract.parent_task_id)
		raise InvalidTaskError(TaskErrorCode.DEPENDENCY_CYCLE, "An executing task may only wait on its descendants")

	async def _drive(self, task_id: str) -> TaskRecord | _TaskFailure:
		with task_execution_scope(task_id), bind_task(None):
			outcome: TaskRecord | _TaskFailure | None = None
			try:
				record = await self._prepare_dependencies(task_id)
				if record.status in TERMINAL_STATUSES or record.status == TaskStatus.BLOCKED:
					return await self._reconcile_root(record)
				async with self._slots.slot():
					record = await self.service.get(task_id)
					if record.status != TaskStatus.READY:
						return record
					lease = await self._acquire_claim(record)
					if lease is None:
						return await self.get_task(task_id)
					outcome = await self._owned_outcome(lease)
					record = outcome.record if isinstance(outcome, _TaskFailure) else outcome
					updated = await self._reconcile_root(record)
					if isinstance(outcome, _TaskFailure):
						return _TaskFailure(updated, outcome.error, outcome.runtime_failure)
					return updated
			except asyncio.CancelledError:
				record = await self.get_task(task_id)
				if isinstance(outcome, _TaskFailure):
					return _TaskFailure(record, outcome.error, outcome.runtime_failure)
				if record.status != TaskStatus.CANCELLED:
					raise
				return record

	async def _reconcile_root(self, record: TaskRecord) -> TaskRecord:
		if self._reconciler is None or self._closed or record.status != TaskStatus.BLOCKED:
			return record
		return await self._reconciler.run(record)

	async def _owned_outcome(self, lease: TaskLease) -> TaskRecord | _TaskFailure:
		operation = asyncio.create_task(self._execute_owned(lease))
		try:
			outcome = (await asyncio.gather(asyncio.shield(operation), return_exceptions=True))[0]
		except asyncio.CancelledError:
			operation.cancel()
			return await operation
		if not isinstance(outcome, BaseException):
			return outcome
		if not isinstance(outcome, Exception):
			raise outcome
		record = await self.get_task(lease.task_id)
		attempt = record.attempts[-1]
		if (
			record.status in {TaskStatus.BLOCKED, TaskStatus.FAILED}
			and attempt.attempt_id == lease.attempt_id
			and attempt.error == str(outcome)
		):
			return _TaskFailure(record, outcome, runtime_failure=True)
		raise outcome

	async def _acquire_claim(self, record: TaskRecord) -> TaskLease | None:
		"""Join an in-flight claim before acknowledging cancellation. 确认取消前收拢尚未返回的领取事务。"""
		pending = asyncio.create_task(self._claim(record))
		try:
			return await asyncio.shield(pending)
		except asyncio.CancelledError:
			lease = await pending
			if lease is not None:
				await self.service.cancel_owned(lease, "cancelled_before_execution", SettlementStatus.KNOWN)
			raise

	async def _claim(self, record: TaskRecord) -> TaskLease | None:
		try:
			return await self.service.claim(record.contract.task_id, self._worker_id, record.state_version)
		except TaskError as exc:
			current = await self.get_task(record.contract.task_id)
			if exc.code == TaskErrorCode.REVISION_CONFLICT and current.state_version > record.state_version:
				return None
			raise

	async def _prepare_dependencies(self, task_id: str) -> TaskRecord:
		record = await self.get_task(task_id)
		if record.status != TaskStatus.BLOCKED or record.reason != "dependencies_pending":
			return record
		for dependency_id in record.contract.dependencies:
			dependency = await asyncio.shield(self._start(dependency_id))
			if isinstance(dependency, _TaskFailure) or dependency.status != TaskStatus.ACCEPTED:
				return await self.get_task(task_id)
		current = await self.get_task(task_id)
		if current.status != TaskStatus.BLOCKED or current.cancellation_requested:
			return current
		try:
			return await self.service.activate(task_id, current.state_version)
		except TaskError as exc:
			latest = await self.get_task(task_id)
			if exc.code == TaskErrorCode.REVISION_CONFLICT and latest.state_version > current.state_version:
				return latest
			raise

	async def _execute_owned(self, lease: TaskLease) -> TaskRecord | _TaskFailure:
		operation = asyncio.create_task(self._produce_and_verify(lease))
		monitor = asyncio.create_task(self._monitor(lease))
		try:
			try:
				done, _ = await asyncio.wait({operation, monitor}, return_when=asyncio.FIRST_COMPLETED)
				if operation not in done:
					await monitor
				return await operation
			finally:
				cleanup = asyncio.create_task(self._cleanup_owned(lease, (operation, monitor)))
				try:
					await asyncio.shield(cleanup)
				except asyncio.CancelledError:
					await cleanup
					raise
		except (asyncio.CancelledError, ExecutionCancelledError):
			if not operation.cancelled() and operation.exception() is None:
				outcome = operation.result()
				if isinstance(outcome, _TaskFailure):
					return outcome
			return await self.service.cancel_owned(lease, "execution_cancelled", SettlementStatus.UNKNOWN)

	async def _cleanup_owned(self, lease: TaskLease, operations: tuple[asyncio.Task, ...]) -> None:
		"""Join execution and monitoring before reporting cancellation. 报告取消前收拢执行与监控，保留真实故障。"""
		for operation in operations:
			await self._stop(operation)
		failed = tuple(
			operation
			for operation in operations
			if not operation.cancelled()
			and operation.exception() is not None
			and not isinstance(operation.exception(), ExecutionCancelledError)
		)
		await self._record_failed_operation(lease, failed)
		if failed:
			errors = []
			for operation in operations:
				if operation in failed:
					if (error := operation.exception()) is not None:
						errors.append(error)
				elif not operation.cancelled() and operation.exception() is None:
					outcome = operation.result()
					if isinstance(outcome, _TaskFailure):
						errors.append(outcome.error)
			if len(errors) == 1:
				raise errors[0]
			raise BaseExceptionGroup("Task execution cleanup failed", errors)

	async def _record_failed_operation(self, lease: TaskLease, operations: tuple[asyncio.Task, ...]) -> None:
		"""Persist unexpected failures without swallowing their original exceptions. 记录意外失败但不吞掉原始异常。"""
		errors = [task.exception() for task in operations if not task.cancelled() and task.exception() is not None]
		if not errors:
			return
		record = await self.get_task(lease.task_id)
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

	async def _produce_and_verify(self, lease: TaskLease) -> TaskRecord | _TaskFailure:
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
			result = await self._agent_outcome(TaskExecution(record, lease, prepared))
		if isinstance(result, Exception) and not isinstance(result, ExecutionCancelledError):
			settlement = asyncio.create_task(self.service.settle(lease, str(result), SettlementStatus.UNKNOWN))
			try:
				record = await asyncio.shield(settlement)
			except asyncio.CancelledError:
				record = await settlement
			return _TaskFailure(record, result)
		if isinstance(result, BaseException):
			raise result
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
		return await self._verify(lease, record, related)

	async def _agent_outcome(self, execution: TaskExecution) -> TaskResult | BaseException:
		"""Retain execution cleanup failures when the owner is cancelled. 所有者取消时保留执行清理错误。"""
		operation = asyncio.create_task(self._executor.execute(execution))
		try:
			return (await asyncio.gather(asyncio.shield(operation), return_exceptions=True))[0]
		except asyncio.CancelledError:
			await cancel_and_wait(operation)
			raise

	async def _verify(self, lease: TaskLease, record: TaskRecord, related: tuple[TaskRecord, ...]) -> TaskRecord:
		checks = []
		manifest = record.attempts[-1].manifest
		assert manifest is not None
		for check in record.contract.checks:
			verifier = self.resources.verifiers.get_verifier(check.verifier_id)
			check_input = VerificationInput(
				record.model_copy(deep=True),
				check.model_copy(deep=True),
				manifest.requirements,
				self.resources.artifacts,
				tuple(item.model_copy(deep=True) for item in related),
			)
			verification = await verifier(check_input)
			if not isinstance(verification, VerificationRecord):
				raise InvalidTaskError(
					TaskErrorCode.INVALID_CONTRACT, f"Verifier {check.verifier_id} must return VerificationRecord"
				)
			for ref in verification.evidence:
				await self.resources.artifacts.read(ref)
			checks.append(verification)
		return await self.service.finish_verification(lease, tuple(checks))

	async def _prepare_workspace(self, contract: TaskContract, lease: TaskLease) -> WorkspaceHandle | None:
		if contract.workspace is None:
			return None
		provider = self.resources.workspaces
		if provider is None:
			raise MissingServiceError("Task workspace operation requires TaskResources.workspaces")
		handle = await provider.prepare(contract, lease)
		if handle.lease != lease:
			raise TaskConflictError(TaskErrorCode.OWNERSHIP_CONFLICT, "Workspace belongs to another attempt")
		await self._attach_workspace(handle, provider)
		if contract.workspace.apply_dependency_patches:
			patches = []
			for task_id in contract.dependencies:
				dependency = await self.get_task(task_id)
				result = dependency.attempts[-1].result
				assert result is not None
				for ref in result.artifacts:
					if ref.media_type == "text/x-diff":
						patches.append(await self.resources.artifacts.read(ref))
			await provider.integrate(handle, tuple(patches))
		return handle

	async def _attach_workspace(self, handle: WorkspaceHandle, provider: WorkspaceProvider) -> None:
		"""Wait for commit before deciding resource ownership. 等待提交结论后再判定资源归属。"""
		operation = asyncio.create_task(
			self.service.attach_workspace(
				handle.lease,
				WorkspaceRecord(
					root=handle.root,
					base_revision=handle.base_revision,
					contains_effects=handle.contains_effects,
					allowed_paths=handle.allowed_paths,
				),
			)
		)
		attached = False
		try:
			try:
				await asyncio.shield(operation)
			finally:
				if not operation.done():
					await operation
				attached = not operation.cancelled() and operation.exception() is None
		finally:
			if not attached:
				await provider.release(handle)

	async def _snapshot_workspace(self, handle: WorkspaceHandle) -> ArtifactRef:
		from axc_agent_engine.plugins.runtime.task_runtime.domain.artifacts import artifact_reference
		from axc_agent_engine.plugins.runtime.task_runtime.domain.workspace_lifecycle import attach_patch

		if self.resources.workspaces is None:
			raise MissingServiceError("Task workspace operation requires TaskResources.workspaces")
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
				raise ExecutionCancelledError(record.reason)
			if asyncio.get_running_loop().time() >= deadline:
				raise ExecutionCancelledError("task_execution_deadline")
			try:
				await self.service.renew(lease)
			except TaskError as exc:
				if exc.code != TaskErrorCode.INVALID_TRANSITION:
					raise
				current = await self.get_task(lease.task_id)
				if current.cancellation_requested:
					raise ExecutionCancelledError(current.reason) from exc
				if current.status == TaskStatus.BLOCKED:
					raise ExecutionCancelledError(current.reason) from exc
				if current.status not in TERMINAL_STATUSES | {TaskStatus.READY}:
					raise
				# The joined renewal may have replaced cancellation with a handled conflict. 收拢续租可能将取消转为已处理冲突。
				if (monitor := asyncio.current_task()) is not None and monitor.cancelling():
					raise asyncio.CancelledError from exc
				await asyncio.Future()  # Let the completed operation return its result. 由完成的操作返回结果。

	async def cancel_task(self, task_id: str, *, expected_version: int | None, reason: str) -> TaskRecord:
		self._require_open()
		record = await self.service.cancel(task_id, expected_version, reason)
		worker = self._running.get(task_id)
		if record.cancellation_requested and worker is not None and not worker.cancelling():
			worker.cancel()
		return record

	async def recover_tasks(self) -> list[TaskRecord]:
		self._require_open()
		recovered = await self.service.recover()
		async for record in self.service.iter_tasks(("blocked",)):
			if record.contract.parent_task_id is None:
				await self._reconcile_root(record)
		return [await self.get_task(record.contract.task_id) for record in recovered]

	async def reconcile_effects(
		self, task_id: str, *, expected_version: int, resolution: EffectResolution
	) -> TaskRecord:
		self._require_open()
		if not isinstance(resolution, EffectResolution):
			raise InvalidTaskError(
				TaskErrorCode.INVALID_CONTRACT, f"Task {task_id}: resolution must be EffectResolution"
			)
		return await self.service.resolve(task_id, expected_version, resolution)

	async def close(self) -> None:
		self._closed = True
		workers = tuple(self._running.values())
		for worker in workers:
			if not worker.cancelling():
				worker.cancel()
		results: list[object] = list(await asyncio.gather(*workers, return_exceptions=True))
		if self._reconciler is not None:
			results.extend(await asyncio.gather(self._reconciler.close(), return_exceptions=True))
		self._running.clear()
		for result in results:
			if isinstance(result, (TaskRecord, _TaskFailure, Exception)):
				_execution_result(result)

	def _require_open(self) -> None:
		if self._closed:
			raise TaskConflictError(TaskErrorCode.INVALID_TRANSITION, "Task runtime is closed")

	@staticmethod
	async def _stop(task: asyncio.Task) -> None:
		if not task.done():
			task.cancel()
		await asyncio.gather(task, return_exceptions=True)

"""Cancel initialization at real transaction boundaries. 在真实事务边界取消任务初始化。"""

import asyncio
import threading

import pytest

from axc_agent_engine.host import SQLiteTaskStore, TaskConflictError
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import TaskBinding
from tests.task_fixtures import contract
from tests.tasks.test_cancellation_race import WaitingModel, add_requirement, compose_host
from tests.tasks.test_protocol_guards import preparation
from tests.tasks.test_store_service import candidate

STAGES = {
	"sources": "ContextBuilder.build.<locals>.<lambda>",
	"context": "TaskService.attach_context.<locals>.apply",
	"authority": "TaskBinding.authority",
}


class TransactionBarrier:
	"""Control timing without replacing transaction results. 只控制时序，不替换事务结果。"""

	def __init__(self, backing, stage, phase):
		self.backing, self.stage, self.phase = backing, stage, phase
		self.armed = False
		self.entered, self.release, self.cancelling = asyncio.Event(), asyncio.Event(), asyncio.Event()
		self.thread_release = threading.Event()
		self.active = 0
		self.loop = asyncio.get_running_loop()

	async def read(self, scope, operation):
		return await self.backing.read(scope, operation)

	async def transact(self, scope, operation):
		if operation.__qualname__ == "TaskService.cancel.<locals>.<lambda>":
			self.cancelling.set()
		if not self.armed or operation.__qualname__ != STAGES[self.stage]:
			return await self.backing.transact(scope, operation)
		self.armed = False
		pending = asyncio.create_task(self._run(scope, operation))
		try:
			return await asyncio.shield(pending)
		except asyncio.CancelledError:
			await pending
			raise

	async def _run(self, scope, operation):
		self.active += 1
		try:
			if self.phase == "before":
				self.entered.set()
				await self.release.wait()
			callback = self._inside(operation) if self.phase == "inside" else operation
			result = await self.backing.transact(scope, callback)
			if self.phase == "after":
				self.entered.set()
				await self.release.wait()
			return result
		finally:
			self.active -= 1

	def _inside(self, operation):
		def apply(tx):
			self.loop.call_soon_threadsafe(self.entered.set)
			if not self.thread_release.wait(5):
				raise TimeoutError("Transaction barrier was not released")
			return operation(tx)

		return apply

	def unblock(self):
		self.release.set()
		self.thread_release.set()


async def cancel_at_boundary(root, backing, stage, phase, child):
	store = TransactionBarrier(backing, stage, phase)
	model = WaitingModel()
	model.release.set()
	host = await compose_host(root, store, model)
	callers = []
	try:
		await add_requirement(host.tasks)
		await host.tasks.submit_task(contract(), "root")
		if child:
			callers.append(asyncio.create_task(host.tasks.execute_task("task")))
			await asyncio.wait_for(model.started.wait(), 5)
			parent = await host.tasks.get_task("task")
			item = contract("child", parent_task_id="task", parent_attempt_id=parent.attempts[-1].attempt_id)
			await host.tasks.submit_task(item, "child")
		store.armed = True
		callers.append(asyncio.create_task(host.tasks.execute_task("child" if child else "task")))
		await asyncio.wait_for(store.entered.wait(), 5)
		stop_started = asyncio.get_running_loop().time()
		stopping = asyncio.create_task(
			host.tasks.cancel_task("task", expected_version=None, reason="stop_initialization")
		)
		await asyncio.wait_for(store.cancelling.wait(), 5)
		if phase != "inside":
			await asyncio.wait_for(stopping, 5)
		store.unblock()
		await asyncio.wait_for(stopping, 5)
		results = await asyncio.wait_for(asyncio.gather(*callers), 5)
		assert asyncio.get_running_loop().time() - stop_started < 5
		assert all(result.cancellation_requested for result in results)
		assert all(result.status == "blocked" and result.attempts[-1].reconciliation_required for result in results)
		assert not model.active and not model.closed and not store.active and not host.tasks._running
		return await host.tasks.get_task("child" if child else "task")
	finally:
		store.unblock()
		try:
			await host.close()
		finally:
			await asyncio.gather(*callers, return_exceptions=True)


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("phase", ["before", "after"])
@pytest.mark.parametrize("child", [False, True])
async def test_public_cancel_during_initialization_keeps_stop_semantics(store, tmp_path, stage, phase, child):
	record = await cancel_at_boundary(tmp_path, store, stage, phase, child)
	reopened = await compose_host(tmp_path, store, WaitingModel())
	try:
		assert await reopened.tasks.get_task(record.contract.task_id) == record
		await reopened.tasks.recover_tasks()
		assert await reopened.tasks.get_task(record.contract.task_id) == record
	finally:
		await reopened.close()


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("child", [False, True])
async def test_cancel_waits_for_real_sqlite_initialization_transaction(tmp_path, stage, child):
	store = SQLiteTaskStore(tmp_path / "initialization.sqlite")
	await store.initialize()
	record = await cancel_at_boundary(tmp_path, store, stage, "inside", child)
	assert await SQLiteTaskStore(store.path).read("project", lambda tx: tx.task(record.contract.task_id)) == record


@pytest.mark.parametrize("change", [{"attempt_id": "old"}, {"worker_id": "other"}, {"fence": 9}])
async def test_cancel_does_not_hide_foreign_context_or_authority_owner(service, change):
	lease, manifest = await preparation(service)
	record = await service.get("task")
	await service.cancel("task", record.state_version, "stop")
	foreign = lease.model_copy(update=change)
	with pytest.raises(TaskConflictError) as context:
		await service.attach_context(foreign, manifest)
	with pytest.raises(TaskConflictError) as authority:
		await TaskBinding(contract(), foreign, service, "prompt").guard()
	assert context.value.code == authority.value.code == "ownership_conflict"


async def test_uncancelled_context_and_authority_errors_remain_conflicts(service):
	lease, manifest = await preparation(service)
	await candidate(service, lease)
	with pytest.raises(TaskConflictError) as context:
		await service.attach_context(lease, manifest)
	with pytest.raises(TaskConflictError) as authority:
		await TaskBinding(contract(), lease, service, "prompt").guard()
	assert context.value.code == authority.value.code == "invalid_transition"
	assert not (await service.get("task")).cancellation_requested

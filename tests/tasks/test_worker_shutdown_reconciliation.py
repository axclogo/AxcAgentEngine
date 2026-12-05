"""Distinguish worker shutdown from caller cancellation during SQLite reads. 区分 SQLite 读取期间的关闭与调用者取消。"""

import asyncio
import sqlite3
import threading
from contextvars import ContextVar

import pytest

from axc_agent_engine.host import HostActionRequiredError, SQLiteTaskStore, TaskExecutionError
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution_scope import execution_scope
from tests.task_fixtures import contract
from tests.tasks.test_cancellation_race import add_requirement, compose_host, flattened


class FailedModel:
	model = "reconciliation-shutdown"
	tool_name_mapping = None

	async def stream(self, *args, **kwargs):
		raise RuntimeError("settled provider failure")
		yield

	async def close(self):
		pass


class ReconciliationReadBarrier:
	def __init__(self, runtime, store, monkeypatch):
		self.entered, self.release = threading.Event(), threading.Event()
		self.armed = self.fail = False
		self.owner = None
		marker = ContextVar("reconciliation_reader", default=None)
		run, transact = runtime._reconciler.run, store._transact

		async def marked_run(record):
			token = marker.set(asyncio.current_task() if execution_scope() is not None else None)
			try:
				return await run(record)
			finally:
				marker.reset(token)

		def paused_read(scope_id, operation, readonly=False):
			def apply(tx):
				result = operation(tx)
				if readonly and self.armed and marker.get() is not None:
					self.armed = False
					self.owner = marker.get()
					self.entered.set()
					assert self.release.wait(5), "Read barrier was not released"
					if self.fail:
						raise sqlite3.OperationalError("reconciliation read failed")
				return result

			return transact(scope_id, apply, readonly)

		monkeypatch.setattr(runtime._reconciler, "run", marked_run)
		monkeypatch.setattr(store, "_transact", paused_read)

	async def wait(self):
		assert await asyncio.to_thread(self.entered.wait, 5)

	async def wait_cancelled(self):
		async with asyncio.timeout(3):
			while not self.owner.cancelling():
				await asyncio.sleep(0)


async def compose(root):
	store = SQLiteTaskStore(root / "tasks.sqlite")
	await store.initialize()
	host = await compose_host(root, store, FailedModel())
	await add_requirement(host.tasks)
	await host.tasks.submit_task(contract(), "root")
	return host, store


async def start_with_stale_page(runtime, barrier, monkeypatch):
	ready, release = asyncio.Event(), asyncio.Event()
	iterate = runtime.service.iter_tasks

	async def paused_page(statuses):
		async for record in iterate(statuses):
			if statuses == ("ready", "blocked") and not ready.is_set():
				ready.set()
				await release.wait()
			yield record

	monkeypatch.setattr(runtime.service, "iter_tasks", paused_page)
	runner = asyncio.create_task(runtime.run_workers(poll_interval_seconds=0.01))
	await asyncio.wait_for(ready.wait(), 3)
	try:
		with pytest.raises(TaskExecutionError, match="settled provider failure"):
			await runtime.execute_task("task")
		barrier.armed = True
	finally:
		release.set()
	await barrier.wait()
	return runner


@pytest.mark.parametrize("cancel_runner,fail_read", [(False, False), (True, False), (False, True)])
async def test_close_joins_stale_blocked_worker_without_cancelling_runner(
	tmp_path, monkeypatch, cancel_runner, fail_read
):
	host, store = await compose(tmp_path)
	runtime = host.tasks
	barrier = ReconciliationReadBarrier(runtime, store, monkeypatch)
	runner = await start_with_stale_page(runtime, barrier, monkeypatch)
	before = await runtime.get_task("task")
	barrier.fail = fail_read
	closing = asyncio.create_task(host.close())
	try:
		await barrier.wait_cancelled()
		if cancel_runner:
			runner.cancel()
	finally:
		barrier.release.set()
		results = await asyncio.gather(closing, runner, return_exceptions=True)
	if fail_read:
		assert isinstance(results[1], HostActionRequiredError)
		assert isinstance(results[1].__cause__, sqlite3.OperationalError)
		assert str(results[1].__cause__) == "reconciliation read failed"
		assert results[1] in flattened(results[0])
	elif cancel_runner:
		assert results[0] is None and isinstance(results[1], asyncio.CancelledError)
	else:
		assert results == [None, None]
		assert barrier.owner.cancelled()
	await host.close()
	assert not runtime._running and host.list_agents() == []
	assert await SQLiteTaskStore(store.path).read("project", lambda tx: tx.task("task")) == before


@pytest.mark.parametrize("cancel_runner", [False, True])
async def test_settled_error_survives_cancelled_reconciliation_read(tmp_path, monkeypatch, cancel_runner):
	host, store = await compose(tmp_path)
	runtime = host.tasks
	barrier = ReconciliationReadBarrier(runtime, store, monkeypatch)
	barrier.armed = True
	runner = asyncio.create_task(runtime.run_workers(poll_interval_seconds=0.01))
	await barrier.wait()
	caller = asyncio.create_task(runtime.execute_task("task"))
	await asyncio.sleep(0)
	closing = None
	if cancel_runner:
		runner.cancel()
	else:
		closing = asyncio.create_task(host.close())
	try:
		await barrier.wait_cancelled()
	finally:
		barrier.release.set()
		observed = await asyncio.gather(caller, runner, return_exceptions=True)
	assert isinstance(observed[0], TaskExecutionError)
	assert str(observed[0]) == "settled provider failure"
	if closing is None:
		assert isinstance(observed[1], asyncio.CancelledError)
	else:
		assert observed[1] is None
		failure = (await asyncio.gather(closing, return_exceptions=True))[0]
		assert observed[0] in flattened(failure)
	record = await runtime.get_task("task")
	assert record.status == "blocked" and record.attempts[-1].error == str(observed[0])
	assert record.attempts[-1].reconciliation_required and not record.cancellation_requested
	await host.close()
	assert not runtime._running and host.list_agents() == []
	assert await SQLiteTaskStore(store.path).read("project", lambda tx: tx.task("task")) == record

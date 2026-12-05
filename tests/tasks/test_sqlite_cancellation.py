"""Threaded task storage must finish before acknowledging cancellation. 线程任务存储确认取消前必须完成清理。"""

import asyncio
import sqlite3
import threading

import pytest

from axc_agent_engine.host import HostActionRequiredError, SQLiteTaskStore
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution import AgentTaskExecutor
from axc_agent_engine.plugins.runtime.task_runtime.domain.runtime import TaskRuntime
from tests.task_fixtures import contract
from tests.tasks.test_cancellation_race import add_requirement
from tests.tasks.test_owned_cancellation import verify_candidate
from tests.tasks.test_runtime import resources


@pytest.mark.parametrize("method", ["read", "transact"])
@pytest.mark.parametrize("failed", [False, True])
@pytest.mark.parametrize("cancel_count", [1, 2])
async def test_cancel_joins_sqlite_thread_and_preserves_failure(tmp_path, method, failed, cancel_count):
	store = SQLiteTaskStore(tmp_path / "tasks.sqlite")
	await store.initialize()
	entered, finished = asyncio.Event(), threading.Event()
	release = threading.Event()
	loop = asyncio.get_running_loop()

	def operation(tx):
		loop.call_soon_threadsafe(entered.set)
		try:
			assert release.wait(5)
			if failed:
				raise sqlite3.OperationalError("controlled transaction failure")
			return tx.tasks()
		finally:
			finished.set()

	pending = asyncio.create_task(getattr(store, method)("project", operation))
	await asyncio.wait_for(entered.wait(), 5)
	try:
		for _ in range(cancel_count):
			pending.cancel()
			checkpoint = asyncio.Event()
			loop.call_soon(checkpoint.set)
			await checkpoint.wait()
			assert not pending.done(), "Cancellation abandoned a live SQLite operation"
	finally:
		release.set()
		outcome = (await asyncio.gather(pending, return_exceptions=True))[0]
		await asyncio.to_thread(finished.wait, 5)
	assert finished.is_set()
	if failed:
		assert isinstance(outcome, HostActionRequiredError)
		assert isinstance(outcome.__cause__, sqlite3.OperationalError)
	else:
		assert isinstance(outcome, asyncio.CancelledError)
	assert await store.read("project", lambda tx: tx.tasks()) == []


@pytest.mark.parametrize("storage_failure", [False, True])
async def test_monitor_close_during_completed_renewal_does_not_lose_cancellation(
	tmp_path, monkeypatch, storage_failure
):
	store = SQLiteTaskStore(tmp_path / "tasks.sqlite")
	await store.initialize()
	runtime = TaskRuntime(resources(store), AgentTaskExecutor(lambda _: None))
	await add_requirement(runtime)
	await runtime.service.submit(contract(), "root")
	lease = await runtime.service.claim("task", "worker", 1)
	entered, release = asyncio.Event(), threading.Event()
	loop, original = asyncio.get_running_loop(), store._transact

	def paused(scope_id, operation, readonly=False):
		if operation.__qualname__ == "TaskService.renew.<locals>.apply":
			loop.call_soon_threadsafe(entered.set)
			assert release.wait(5)
			if storage_failure:

				def failed(tx):
					raise sqlite3.OperationalError("renewal storage failure")

				operation = failed
		return original(scope_id, operation, readonly)

	monkeypatch.setattr(store, "_transact", paused)
	monitor = asyncio.create_task(runtime._monitor(lease))
	try:
		await asyncio.wait_for(entered.wait(), 5)
		await verify_candidate(runtime.service, lease, True)
		monitor.cancel()
		release.set()
		done, _ = await asyncio.wait({monitor}, timeout=1)
		assert done, "Completed renewal consumed the only cleanup cancellation"
		outcome = (await asyncio.gather(monitor, return_exceptions=True))[0]
		if storage_failure:
			assert isinstance(outcome, HostActionRequiredError)
			assert isinstance(outcome.__cause__, sqlite3.OperationalError)
		else:
			assert isinstance(outcome, asyncio.CancelledError)
		assert (await runtime.get_task("task")).status == "accepted"
	finally:
		release.set()
		monitor.cancel()
		await asyncio.gather(monitor, return_exceptions=True)
		await runtime.close()

"""Retain settled execution failures alongside cleanup failures. 已结算的执行失败与清理失败共同保留。"""

import asyncio

import pytest

from axc_agent_engine.host import SQLiteTaskStore
from tests.task_fixtures import contract
from tests.tasks.test_cancellation_race import add_requirement, compose_host, flattened


class FailingModel:
	model = "settled-failure-cleanup"
	tool_name_mapping = None

	def __init__(self, monitoring):
		self.monitoring = monitoring
		self.active = self.closed = False

	async def stream(self, *args, **kwargs):
		self.active = True
		try:
			await self.monitoring.wait()
			raise RuntimeError("provider failed before monitor cleanup")
			yield
		finally:
			self.active = False

	async def close(self):
		self.closed = True


def install_barriers(host, model, monitor_error, close_during_cleanup, monkeypatch):
	runtime = host.tasks
	get, produce = runtime.service.get, runtime._produce_and_verify
	completed, closings = [], []

	async def monitor_read(task_id):
		if asyncio.current_task().get_coro().__name__ == "_monitor":
			model.monitoring.set()
			try:
				await asyncio.Event().wait()
			finally:
				raise monitor_error
		return await get(task_id)

	async def settle_before_cleanup(lease):
		outcome = await produce(lease)
		completed.append(outcome)
		if close_during_cleanup:
			closings.append(asyncio.create_task(host.close()))
		return outcome

	monkeypatch.setattr(runtime.service, "get", monitor_read)
	monkeypatch.setattr(runtime, "_produce_and_verify", settle_before_cleanup)
	return completed, closings


@pytest.mark.parametrize("close_during_cleanup", [False, True])
async def test_public_host_preserves_settled_failure_and_monitor_failure(tmp_path, monkeypatch, close_during_cleanup):
	store = SQLiteTaskStore(tmp_path / "tasks.sqlite")
	await store.initialize()
	model = FailingModel(asyncio.Event())
	host = await compose_host(tmp_path, store, model)
	runtime = host.tasks
	monitor_error = OSError("monitor read cleanup failed")
	completed, closings = install_barriers(host, model, monitor_error, close_during_cleanup, monkeypatch)
	try:
		await add_requirement(runtime)
		await runtime.submit_task(contract(), "root")
		outcome = (await asyncio.gather(runtime.execute_task("task"), return_exceptions=True))[0]
		assert isinstance(outcome, ExceptionGroup)
		assert outcome.exceptions == (completed[0].error, monitor_error)
		for result in await asyncio.gather(*closings, return_exceptions=True):
			assert flattened(result) == [completed[0].error, monitor_error]
		record = await runtime.get_task("task")
		assert record.status == "blocked" and not record.cancellation_requested
		assert record.attempts[-1].error == "provider failed before monitor cleanup"
		assert record.attempts[-1].settlement == "outcome_unknown"
		assert record.attempts[-1].reconciliation_required
		assert not model.active and not model.closed and not runtime._running
		assert not host.is_run_active(record.attempts[-1].run_id)
	finally:
		await asyncio.gather(*closings, return_exceptions=True)
		await host.close()
		await model.close()
	assert await SQLiteTaskStore(store.path).read("project", lambda tx: tx.task("task")) == record

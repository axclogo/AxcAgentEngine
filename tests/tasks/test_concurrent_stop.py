"""Join concurrent public executions before releasing borrowed resources. 公开并发执行结束后才归还借用资源。"""

import asyncio
import json
import time
from dataclasses import replace

import pytest

from axc_agent_engine.host import AgentModels, SQLiteTaskStore, create_host, task_runtime_plugin
from tests.task_fixtures import contract
from tests.tasks.test_cancellation_race import add_requirement
from tests.tasks.test_runtime import resources


class ConcurrentModel:
	"""Hold a real file per active model stream. 每个活动模型流持有独立真实文件。"""

	model = "concurrent-stop"
	tool_name_mapping = None

	def __init__(self, root, parallel=10):
		self.root = root
		self.parallel = parallel
		self.started, self.cleaning, self.release = asyncio.Event(), asyncio.Event(), asyncio.Event()
		self.handles = []
		self.active = self.peak = self.cleanups = 0
		self.closed = False

	async def stream(self, *args, **kwargs):
		with (self.root / f"stream-{len(self.handles)}.txt").open("w") as handle:
			self.handles.append(handle)
			self.active += 1
			self.peak = max(self.peak, self.active)
			if self.active == self.parallel:
				self.started.set()
			try:
				handle.write("started\n")
				handle.flush()
				await asyncio.Event().wait()
				yield
			finally:
				self.cleanups += 1
				if self.cleanups == self.parallel:
					self.cleaning.set()
				await self.release.wait()
				handle.write("stopped\n")
				self.active -= 1

	async def close(self):
		assert not self.active
		self.closed = True


async def compose(root, model):
	store = SQLiteTaskStore(root / "tasks.sqlite")
	await store.initialize()
	configuration = replace(resources(store), max_concurrent=model.parallel)
	host = create_host(runtime_plugins=(task_runtime_plugin(configuration),))
	path = root / "agent.yaml"
	path.write_text("name: worker\nruntime: {strategy: react}\n")
	await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
	return host


async def test_ten_public_executions_stop_join_and_restart_without_resuming(tmp_path):
	model = ConcurrentModel(tmp_path)
	host = await compose(tmp_path, model)
	tasks = host.tasks
	callers = []
	try:
		await add_requirement(host.tasks)
		for index in range(10):
			await host.tasks.submit_task(contract(f"task-{index}"), f"key-{index}")
			callers.append(asyncio.create_task(host.tasks.execute_task(f"task-{index}")))
		await asyncio.wait_for(model.started.wait(), 5)
		started = time.perf_counter()
		records = await asyncio.gather(*(host.tasks.get_task(f"task-{index}") for index in range(10)))
		await asyncio.gather(
			*(host.tasks.cancel_task(r.contract.task_id, expected_version=None, reason="stop") for r in records)
		)
		await asyncio.wait_for(model.cleaning.wait(), 5)
		closing = asyncio.create_task(host.close())
		with pytest.raises(TimeoutError):
			await asyncio.wait_for(asyncio.shield(closing), 0.02)
		model.release.set()
		results = await asyncio.wait_for(asyncio.gather(*callers, closing), 5)
		elapsed = time.perf_counter() - started
		assert elapsed < 5 and model.peak == 10 and model.active == 0 and not model.closed
		assert all(handle.closed for handle in model.handles)
		assert all(r.status == "blocked" and r.cancellation_requested for r in results[:-1])
		assert not tasks._running
		(tmp_path / "stop-metrics.json").write_text(json.dumps({"overlap": model.peak, "stop_seconds": elapsed}))
	finally:
		model.release.set()
		await host.close()
		await asyncio.gather(*callers, return_exceptions=True)
	await model.close()
	await verify_restart(tmp_path, results[:-1])


async def verify_restart(root, records):
	model = ConcurrentModel(root)
	host = await compose(root, model)
	try:
		await host.tasks.recover_tasks()
		for record in records:
			assert await host.tasks.execute_task(record.contract.task_id) == record
			assert record.attempts[-1].settlement == "outcome_unknown"
			assert record.attempts[-1].reconciliation_required
		assert not model.handles
	finally:
		await host.close()
	await model.close()

"""Persisted ready rows survive worker startup and restart. 持久就绪记录不依赖工作进程的启动时序。"""

import asyncio
from types import SimpleNamespace

import pytest

from axc_agent_engine.host import TaskWaitTimeoutError
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution import AgentTaskExecutor
from axc_agent_engine.plugins.runtime.task_runtime.domain.runtime import TaskRuntime
from axc_agent_engine.plugins.runtime.task_runtime.models import TaskStatus
from tests.task_fixtures import contract, submitted_event
from tests.tasks.test_runtime import resources, response


async def test_submit_before_worker_start_and_competing_workers_execute_once(service):
	calls = []

	async def stream(*args, **kwargs):
		calls.append(kwargs["options"].metadata["task_id"])
		await asyncio.sleep(0.02)
		yield await submitted_event(response())

	executor = AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream))
	first = TaskRuntime(resources(service.store), executor)
	second = TaskRuntime(resources(service.store), executor)
	await first.submit_task(contract(), "key")
	assert calls == []
	workers = [asyncio.create_task(runtime.run_workers(poll_interval_seconds=0.01)) for runtime in (first, second)]
	try:
		result = await first.wait_task("task", timeout_seconds=3)
		assert result.status == TaskStatus.ACCEPTED
		assert calls == ["task"]
	finally:
		await first.close()
		await second.close()
		await asyncio.gather(*workers)


async def test_wait_timeout_is_explicit_without_cancelling_execution(service):
	entered, release = asyncio.Event(), asyncio.Event()

	async def stream(*args, **kwargs):
		entered.set()
		await release.wait()
		yield await submitted_event(response())

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)))
	await runtime.submit_task(contract(), "key")
	worker = asyncio.create_task(runtime.execute_task("task"))
	try:
		await asyncio.wait_for(entered.wait(), 3)
		with pytest.raises(TaskWaitTimeoutError, match="task"):
			await runtime.wait_task("task", timeout_seconds=0.02)
		result = await runtime.get_task("task")
		assert entered.is_set()
		assert result.status == TaskStatus.RUNNING
		assert result.cancellation_requested is False
		release.set()
		assert (await worker).status == TaskStatus.ACCEPTED
		assert (await runtime.wait_task("task", timeout_seconds=3)).status == TaskStatus.ACCEPTED
	finally:
		release.set()
		await runtime.close()
		await asyncio.gather(worker, return_exceptions=True)


async def test_scheduler_isolates_provider_failure_and_persists_unknown_state(service):
	async def stream(*args, **kwargs):
		if kwargs["options"].metadata["task_id"] == "task":
			raise RuntimeError("provider broken")
		yield await submitted_event(response())

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)))
	await runtime.submit_task(contract(), "key")
	worker = asyncio.create_task(runtime.run_workers(poll_interval_seconds=0.01))
	try:
		async with asyncio.timeout(3):
			while (await runtime.get_task("task")).status != TaskStatus.BLOCKED:
				await asyncio.sleep(0.01)
		assert not worker.done()
		assert (await runtime.get_task("task")).attempts[-1].error == "provider broken"
		await runtime.submit_task(contract("next"), "next")
		async with asyncio.timeout(3):
			while (await runtime.get_task("next")).status != TaskStatus.ACCEPTED or runtime._running:
				await asyncio.sleep(0.01)
		assert not worker.done()
	finally:
		await runtime.close()
		await worker

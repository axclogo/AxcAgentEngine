"""Persisted ready rows survive worker startup and restart. 持久就绪记录不依赖工作进程的启动时序。"""

import asyncio
from types import SimpleNamespace

import pytest

from axc_agent_engine.plugins.task_runtime.domain.execution import AgentTaskExecutor
from axc_agent_engine.plugins.task_runtime.domain.runtime import TaskRuntime
from axc_agent_engine.plugins.task_runtime.models import TaskStatus
from tests.task_fixtures import contract, submitted_event
from tests.tasks.test_runtime import resources, response


async def test_submit_before_worker_start_and_competing_workers_execute_once(service):
	calls = []

	async def stream(*args, **kwargs):
		calls.append(kwargs["metadata"]["task_id"])
		await asyncio.sleep(0.02)
		yield await submitted_event(response())

	executor = AgentTaskExecutor(lambda name: SimpleNamespace(stream=stream))
	first = TaskRuntime(resources(service.store), executor)
	second = TaskRuntime(resources(service.store), executor)
	await first.submit(contract(), "key")
	assert calls == []
	workers = [asyncio.create_task(runtime.serve(0.01)) for runtime in (first, second)]
	try:
		result = await first.wait("task", 3)
		assert result.status == TaskStatus.ACCEPTED
		assert calls == ["task"]
	finally:
		await first.close()
		await second.close()
		await asyncio.gather(*workers)


async def test_wait_timeout_returns_truth_without_cancelling_execution(service):
	entered, release = asyncio.Event(), asyncio.Event()

	async def stream(*args, **kwargs):
		entered.set()
		await release.wait()
		yield await submitted_event(response())

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: SimpleNamespace(stream=stream)))
	await runtime.submit(contract(), "key")
	worker = asyncio.create_task(runtime.execute("task"))
	try:
		await asyncio.wait_for(entered.wait(), 3)
		result = await runtime.wait("task", 0.02)
		assert entered.is_set()
		assert result.status == TaskStatus.RUNNING
		assert result.cancellation_requested is False
		release.set()
		assert (await worker).status == TaskStatus.ACCEPTED
		assert (await runtime.wait("task", 3)).status == TaskStatus.ACCEPTED
	finally:
		release.set()
		await runtime.close()
		await asyncio.gather(worker, return_exceptions=True)


async def test_scheduler_exposes_fatal_failure_and_persists_unknown_state(service):
	async def stream(*args, **kwargs):
		raise RuntimeError("provider broken")
		yield await submitted_event(response())

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: SimpleNamespace(stream=stream)))
	await runtime.submit(contract(), "key")
	with pytest.raises(RuntimeError, match="provider broken"):
		await asyncio.wait_for(runtime.serve(0.01), 3)
	assert (await runtime.get("task")).status == TaskStatus.BLOCKED
	await runtime.close()

"""Batch DAGs retain per-task facts across partial completion. 批次依赖图保留逐任务完成事实。"""

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

from axc_agent_engine.plugins.runtime.task_runtime.domain.execution import AgentTaskExecutor
from axc_agent_engine.plugins.runtime.task_runtime.domain.runtime import TaskRuntime
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError
from axc_agent_engine.plugins.runtime.task_runtime.models import TaskStatus, TaskSubmission
from tests.task_fixtures import contract, submitted_event
from tests.tasks.test_runtime import resources, response


async def test_batch_forward_dependencies_run_without_holding_capacity(service):
	order = []

	async def stream(*args, **kwargs):
		order.append(kwargs["options"].metadata["task_id"])
		yield await submitted_event(response())

	runtime = TaskRuntime(
		replace(resources(service.store), max_concurrent=1),
		AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)),
	)
	consumer = contract("consumer").model_copy(update={"dependencies": ("producer",)})
	await runtime.submit_tasks(
		(
			TaskSubmission(contract=consumer, idempotency_key="consumer"),
			TaskSubmission(contract=contract("producer"), idempotency_key="producer"),
		)
	)
	results = await asyncio.wait_for(runtime.execute_tasks(("consumer", "producer")), 5)
	assert all(item.status == TaskStatus.ACCEPTED for item in results)
	assert order == ["producer", "consumer"]
	await runtime.close()


async def test_batch_cycle_is_rejected_atomically(service):
	submissions = tuple(
		TaskSubmission(contract=contract(name).model_copy(update={"dependencies": (dependency,)}), idempotency_key=name)
		for name, dependency in (("first", "second"), ("second", "first"))
	)
	with pytest.raises(TaskError, match="cycle"):
		await service.submit_many(submissions)
	assert await service.list_tasks() == []


async def test_batch_failure_does_not_commit_prefix(service):
	submissions = (
		TaskSubmission(contract=contract("first"), idempotency_key="first"),
		TaskSubmission(
			contract=contract("second").model_copy(update={"dependencies": ("missing",)}), idempotency_key="second"
		),
	)
	with pytest.raises(TaskError):
		await service.submit_many(submissions)
	assert await service.list_tasks() == []


async def test_batch_wait_timeout_preserves_completed_result(service):
	entered, release = asyncio.Event(), asyncio.Event()

	async def stream(*args, **kwargs):
		if kwargs["options"].metadata["task_id"] == "slow":
			entered.set()
			await release.wait()
		yield await submitted_event(response())

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)))
	await runtime.submit_tasks(
		tuple(TaskSubmission(contract=contract(name), idempotency_key=name) for name in ("fast", "slow"))
	)
	waiter = asyncio.create_task(runtime.execute_tasks(("fast", "slow")))
	await entered.wait()
	await runtime.execute_task("fast")
	waiter.cancel()
	with pytest.raises(asyncio.CancelledError):
		await waiter
	assert (await runtime.get_task("fast")).status == TaskStatus.ACCEPTED
	assert (await runtime.get_task("slow")).status == TaskStatus.RUNNING
	release.set()
	assert (await runtime.execute_task("slow")).status == TaskStatus.ACCEPTED
	await runtime.close()

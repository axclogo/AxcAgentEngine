"""Cancellation and context isolation regressions. 取消与上下文隔离回归。"""

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

from axc_agent_engine.extensions.errors import StateConflictError
from axc_agent_engine.extensions.host import HostServices
from axc_agent_engine.plugin_support.concurrency import ExecutionLimiter
from axc_agent_engine.plugin_support.execution_slots import suspend_execution_slots
from axc_agent_engine.plugins.runtime.task_runtime.contracts import TASKS
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import TaskBinding, bind_task, current_binding
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution import AgentTaskExecutor
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution_scope import task_execution_scope
from axc_agent_engine.plugins.runtime.task_runtime.domain.runtime import TaskRuntime
from axc_agent_engine.plugins.runtime.task_runtime.plugin import task_runtime_plugin
from axc_agent_engine.plugins.runtime.task_runtime.verification import VerifierRegistry
from tests.host import host_engine
from tests.task_fixtures import candidate_response, contract, submitted_event
from tests.tasks.test_authority import parent_and_child
from tests.tasks.test_runtime import resources, response, verify_count
from tests.tasks.test_runtime_boundaries import executor


async def test_cancelled_parent_does_not_wait_to_reacquire_execution_capacity():
	limiter = ExecutionLimiter(1)
	waiting = asyncio.Event()

	async def parent():
		with task_execution_scope("parent"):
			async with limiter.slot(), suspend_execution_slots():
				waiting.set()
				await asyncio.Future()

	task = asyncio.create_task(parent())
	await waiting.wait()
	try:
		async with limiter.slot():
			task.cancel()
			done, _ = await asyncio.wait({task}, timeout=0.2)
			assert task in done, "Cancellation is blocked by unrelated execution capacity"
	finally:
		task.cancel()
		await asyncio.gather(task, return_exceptions=True)
	async with limiter.slot():
		pass


async def test_child_verifier_does_not_inherit_parent_execution_authority(service):
	lease, child = await parent_and_child(service)
	registry = VerifierRegistry()

	async def verify(request):
		assert current_binding() is None
		return await verify_count(request)

	registry.register_verifier(
		"test_verifier",
		verify,
		description="Verify the fixture contract independently",
		rule_schema={"type": "object", "additionalProperties": False},
	)
	runtime = TaskRuntime(replace(resources(service.store), verifiers=registry), executor())
	await runtime.submit_task(child, "child")
	parent = await service.get("task")
	with bind_task(TaskBinding(parent.contract, lease, runtime.service, "parent input")):
		assert (await runtime.execute_task("child")).status == "accepted"
	await runtime.close()


async def test_unexpected_executor_error_records_unknown_outcome_immediately(service):
	async def stream(*args, **kwargs):
		raise KeyError("provider response missing field")
		yield await submitted_event(response())

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda _: SimpleNamespace(stream_run=stream)))
	await runtime.submit_task(contract(), "root")
	with pytest.raises(KeyError):
		await runtime.execute_task("task")
	assert (await runtime.get_task("task")).status == "blocked"
	await runtime.close()


async def test_close_cannot_race_scheduler_into_starting_new_work(service, monkeypatch):
	runtime = TaskRuntime(resources(service.store), executor())
	await runtime.submit_task(contract(), "root")
	entered, release = asyncio.Event(), asyncio.Event()
	original = runtime.service.iter_tasks

	async def paused_scan(statuses):
		async for row in original(statuses):
			entered.set()
			await release.wait()
			yield row

	monkeypatch.setattr(runtime.service, "iter_tasks", paused_scan)
	worker = asyncio.create_task(runtime.run_workers(poll_interval_seconds=0.01))
	await entered.wait()
	await runtime.close()
	release.set()
	await worker
	assert (await runtime.get_task("task")).attempts == ()


async def test_task_checkpoints_cannot_resume_or_fork_outside_runtime(service, tmp_path):
	from axc_agent_engine.adapters.storage.checkpoints import InMemoryCheckpointStore
	from axc_agent_engine.extensions.models import AgentModels
	from tests.engine.test_engine_task_lifecycle import SequenceLLMProvider, _write_agent_yaml

	checkpoints = InMemoryCheckpointStore()
	engine = host_engine(
		runtime_plugins=(task_runtime_plugin(resources(service.store)),),
		services=HostServices(checkpoint_store=checkpoints),
	)
	model = SequenceLLMProvider([candidate_response(response())])
	agent = await engine.load_agent_template(_write_agent_yaml(str(tmp_path), "worker")).instantiate(
		models=AgentModels(default=model)
	)
	await engine.capabilities.require(TASKS).submit_task(contract(), "root")
	record = await engine.capabilities.require(TASKS).execute_task("task")
	run_id = record.attempts[-1].run_id
	cuts = await checkpoints.list_checkpoints(run_id)
	assert cuts and all(cut.state["task_attempt"]["attempt_id"] == record.attempts[-1].attempt_id for cut in cuts)
	cut = cuts[0]
	assert not cut.forkable
	with pytest.raises(StateConflictError, match="TaskRuntime"):
		await agent.fork_run(run_id, cut.id)
	await checkpoints.delete_run(run_id)
	await checkpoints.save_checkpoint(cut)
	with pytest.raises(StateConflictError, match="owning execution extension"):
		await agent.resume_run(run_id)
	assert len(model.calls) == 1
	await engine.close()


async def test_expired_recovered_lease_stops_the_old_worker(service, monkeypatch):
	from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError
	from axc_agent_engine.plugins.runtime.task_runtime.models import ExecutionPolicy

	entered, stopped = asyncio.Event(), asyncio.Event()

	async def stream(*args, **kwargs):
		try:
			entered.set()
			await asyncio.Future()
			yield await submitted_event(response())
		finally:
			stopped.set()

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda _: SimpleNamespace(stream_run=stream)))
	await runtime.submit_task(contract(policy=ExecutionPolicy(lease_seconds=1)), "root")
	worker = asyncio.create_task(runtime.execute_task("task"))
	await entered.wait()
	expires = (await runtime.get_task("task")).attempts[-1].lease_until
	if hasattr(service.store, "_clock"):
		monkeypatch.setattr(service.store, "_clock", lambda: expires + 1)
	else:
		from axc_agent_engine.adapters.storage import sqlite_tasks

		monkeypatch.setattr(sqlite_tasks, "time", SimpleNamespace(time=lambda: expires + 1))
	await runtime.recover_tasks()
	with pytest.raises(TaskError):
		await asyncio.wait_for(worker, 2)
	assert stopped.is_set()
	assert (await runtime.get_task("task")).status == "blocked"
	await runtime.close()


async def test_shutdown_joins_claim_commit_and_settles_without_starting_executor(service, monkeypatch):
	runtime = TaskRuntime(resources(service.store), executor())
	await runtime.submit_task(contract(), "root")
	committed, release = asyncio.Event(), asyncio.Event()
	original = runtime._claim

	async def slow_claim(record):
		lease = await original(record)
		committed.set()
		await release.wait()
		return lease

	monkeypatch.setattr(runtime, "_claim", slow_claim)
	caller = asyncio.create_task(runtime.execute_task("task"))
	await committed.wait()
	closing = asyncio.create_task(runtime.close())
	await asyncio.sleep(0)
	release.set()
	await asyncio.wait_for(closing, 1)
	await asyncio.gather(caller, return_exceptions=True)
	record = await runtime.get_task("task")
	assert record.status == "cancelled"
	assert record.attempts[-1].settlement == "known"
	assert record.attempts[-1].manifest is None


async def test_parent_can_export_an_accepted_childs_original_artifact(service):
	async def stream(*args, **kwargs):
		binding = current_binding()
		if binding.lease.task_id == "task":
			await runtime.submit_task(
				contract("child", parent_task_id="task", parent_attempt_id=binding.lease.attempt_id), "child"
			)
			child = await runtime.execute_task("child")
			refs = child.attempts[-1].result.artifacts
		else:
			refs = (await runtime.publish_artifact(binding.lease, b"child result", "text/plain"),)
		yield await submitted_event(
			{
				"output": {"count": 1},
				"completed_requirements": ["R1"],
				"artifacts": [ref.model_dump(mode="json") for ref in refs],
			}
		)

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda _: SimpleNamespace(stream_run=stream)))
	await runtime.submit_task(contract(), "root")
	result = await runtime.execute_task("task")
	assert result.status == "accepted"
	assert result.attempts[-1].result.artifacts[0].producer_task_id == "child"
	await runtime.close()


async def test_competing_dependency_activation_returns_current_state(service, monkeypatch):
	runtime = TaskRuntime(resources(service.store), executor())
	await runtime.submit_task(contract("dependency"), "dependency")
	await runtime.submit_task(contract(dependencies=("dependency",)), "root")
	original = runtime.service.activate

	async def competing(task_id, expected_version):
		await service.activate(task_id, expected_version)
		return await original(task_id, expected_version)

	monkeypatch.setattr(runtime.service, "activate", competing)
	assert (await runtime.execute_task("task")).status == "accepted"
	await runtime.close()


async def test_oversized_artifacts_are_rejected_before_reading_bytes(service, monkeypatch):
	from unittest.mock import AsyncMock

	from axc_agent_engine.plugins.runtime.task_runtime.domain.artifacts import artifact_reference
	from axc_agent_engine.plugins.runtime.task_runtime.domain.context import ContextBuilder
	from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError
	from axc_agent_engine.plugins.runtime.task_runtime.models import TaskLease

	lease = TaskLease(scope_id="project", task_id="source", attempt_id="source-attempt", worker_id="host", fence=1)
	ref = artifact_reference(lease, b"x" * 64000, "text/plain")
	base = resources(service.store)
	reader = AsyncMock(side_effect=AssertionError("Do not allocate an oversized payload"))
	monkeypatch.setattr(base.artifacts, "read", reader)
	runtime = TaskRuntime(base, executor())
	item = contract(inputs=(ref,))
	with pytest.raises(TaskError, match="input budget"):
		await runtime.submit_task(item, "root")
	await service.submit(item, "root")
	lease = await service.claim("task", "worker", 1)
	with pytest.raises(TaskError, match="input budget"):
		await ContextBuilder(service.store, base.artifacts).build(await service.get("task"), lease)
	reader.assert_not_awaited()
	await runtime.close()

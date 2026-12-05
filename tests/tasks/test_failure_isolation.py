"""Regression: preserve original errors and isolate failed attempts. 回归：保留原异常并隔离失败尝试。"""

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

from axc_agent_engine.host import (
	AgentModels,
	TaskAgentResolver,
	TaskQuery,
	TaskStatus,
	create_host,
	task_runtime_plugin,
)
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import current_binding
from axc_agent_engine.plugins.runtime.task_runtime.domain.effects import begin_effect
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution import AgentTaskExecutor
from axc_agent_engine.plugins.runtime.task_runtime.domain.runtime import TaskRuntime
from tests.engine.test_engine_task_lifecycle import SequenceLLMProvider
from tests.task_fixtures import candidate_response, contract
from tests.tasks.test_runtime import resources, response


@pytest.mark.parametrize("error_type", [TimeoutError, OSError, ValueError])
async def test_any_unknown_write_error_reconciles_immediately_and_reraises_same_exception(service, error_type):
	original = error_type("write acknowledgement lost")
	reconciled = []

	async def stream(*args, **kwargs):
		binding = current_binding()
		await service.store.transact(service.scope_id, lambda tx: begin_effect(tx, binding.lease, "write", {}))
		raise original
		yield

	async def reconcile(binding):
		reconciled.append(binding.reconciliation_run_id)

	runtime = TaskRuntime(
		resources(service.store), AgentTaskExecutor(lambda _: SimpleNamespace(stream_run=stream)), reconcile
	)
	await runtime.submit_task(contract(), "root")
	try:
		with pytest.raises(error_type) as failure:
			await runtime.execute_task("task")
		assert failure.value is original
		record = await runtime.get_task("task")
		assert record.status == TaskStatus.BLOCKED and len(reconciled) == 1
		assert record.reconciliation_runs[0].status == "no_conclusion"
		assert record.attempts[0].error == str(original)
		await runtime.recover_tasks()
		assert len(reconciled) == 1
	finally:
		await runtime.close()


async def test_workers_resolve_cold_agents_and_continue_after_recorded_task_failure(service, tmp_path):
	path = tmp_path / "worker.yaml"
	path.write_text("name: worker\nruntime: {strategy: react}\n")
	model = SequenceLLMProvider([candidate_response(response())])
	resolved = []

	async def resolve(name):
		resolved.append(name)
		if name == "bad":
			raise TimeoutError("one Agent provider timed out")
		agent = host.find_agent(name)
		return (
			agent
			if agent is not None
			else await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
		)

	resolver: TaskAgentResolver = resolve
	await service.submit(contract("a-bad").model_copy(update={"agent_name": "bad"}), "bad")
	await service.submit(contract("z-good"), "good")
	host = create_host(
		runtime_plugins=(
			task_runtime_plugin(replace(resources(service.store), agent_resolver=resolver, max_concurrent=1)),
		)
	)
	worker = asyncio.create_task(host.tasks.run_workers(poll_interval_seconds=0.01))
	try:
		async with asyncio.timeout(3):
			# Durable outcomes precede consumer cleanup. 持久结论可能早于消费者清理完成。
			while (
				(await host.tasks.get_task("z-good")).status != TaskStatus.ACCEPTED
				or (await host.tasks.get_task("a-bad")).status != TaskStatus.BLOCKED
				or host.tasks._running
			):
				if worker.done():
					await worker
				await asyncio.sleep(0.01)
		assert not worker.done()
		assert (await host.tasks.get_task("a-bad")).attempts[0].error == "one Agent provider timed out"
		assert (await host.tasks.get_task_events("a-bad"))[-1].status == TaskStatus.BLOCKED
		assert (await host.tasks.list_tasks(TaskQuery(statuses=(TaskStatus.ACCEPTED,)))).items[
			0
		].contract.task_id == "z-good"
		assert sorted(resolved) == ["bad", "worker"]
	finally:
		await host.close()
		await asyncio.wait_for(worker, 2)
	assert host.list_agents() == []


async def test_worker_storage_failure_propagates(service, monkeypatch):
	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda _: None))
	original = OSError("task database unavailable")

	async def broken(*args):
		raise original

	monkeypatch.setattr(service.store, "read", broken)
	try:
		with pytest.raises(OSError) as failure:
			await runtime.run_workers()
		assert failure.value is original
	finally:
		await runtime.close()


async def test_worker_verifier_failure_remains_fatal_after_persistence(service, tmp_path):
	from axc_agent_engine.host import VerifierRegistry

	original = RuntimeError("verifier service broken")
	registry = VerifierRegistry()

	async def broken(request):
		raise original

	registry.register_verifier("test_verifier", broken, description="Fail explicitly", rule_schema={"type": "object"})
	host = create_host(runtime_plugins=(task_runtime_plugin(replace(resources(service.store), verifiers=registry)),))
	path = tmp_path / "worker.yaml"
	path.write_text("name: worker\nruntime: {strategy: react}\n")
	try:
		await host.load_agent_template(path).instantiate(
			models=AgentModels(default=SequenceLLMProvider([candidate_response(response())]))
		)
		await host.tasks.submit_task(contract(), "task")
		with pytest.raises(RuntimeError) as failure:
			await asyncio.wait_for(host.tasks.run_workers(poll_interval_seconds=0.01), 2)
		assert failure.value is original
		record = await host.tasks.get_task("task")
		assert record.status == TaskStatus.BLOCKED and record.attempts[0].error == str(original)
		assert (await host.tasks.get_task_events("task"))[-1].status == TaskStatus.BLOCKED
	finally:
		await host.close()

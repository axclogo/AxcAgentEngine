"""Cancellation races at actual store boundaries. 在真实存储边界复现取消竞态。"""

import asyncio
from types import SimpleNamespace

import pytest

from axc_agent_engine.extensions.events import Event
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution import AgentTaskExecutor
from axc_agent_engine.plugins.runtime.task_runtime.domain.ownership import lease_for
from axc_agent_engine.plugins.runtime.task_runtime.domain.runtime import TaskRuntime
from tests.task_fixtures import contract
from tests.tasks.test_runtime import resources


class PausedTransactionStore:
	"""Pause before entering the next write transaction. 在下一次写事务进入前设置屏障。"""

	def __init__(self, store):
		self.store = store
		self.pause_next = False
		self.entered = asyncio.Event()
		self.release = asyncio.Event()

	async def read(self, scope_id, operation):
		return await self.store.read(scope_id, operation)

	async def transact(self, scope_id, operation):
		if self.pause_next:
			self.pause_next = False
			self.entered.set()
			await self.release.wait()
		return await self.store.transact(scope_id, operation)


async def test_close_rechecks_owned_record_inside_cancellation_transaction(service):
	started = asyncio.Event()
	stopped = asyncio.Event()

	async def stream(*args, **kwargs):
		try:
			started.set()
			await asyncio.Event().wait()
			yield Event.done("unreachable")
		finally:
			stopped.set()

	store = PausedTransactionStore(service.store)
	runtime = TaskRuntime(resources(store), AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)))
	await runtime.submit_task(contract(), "key")
	running = asyncio.create_task(runtime.execute_task("task"))
	await asyncio.wait_for(started.wait(), 5)
	before = await service.get("task")
	store.pause_next = True
	closing = asyncio.create_task(runtime.close())
	try:
		await asyncio.wait_for(store.entered.wait(), 5)
		assert stopped.is_set()
		updated = await service.renew(lease_for(before))
		assert updated.state_version == before.state_version + 1
	finally:
		store.release.set()
		outcomes = await asyncio.gather(closing, running, return_exceptions=True)
	assert outcomes[0] is None, outcomes
	assert outcomes[1].status == "blocked"
	assert outcomes[1].cancellation_requested
	assert outcomes[1].attempts[-1].reconciliation_required
	assert outcomes[1].attempts[-1].settlement == "outcome_unknown"
	assert not runtime._running


async def test_close_preserves_agent_failure_completed_before_cancellation_cleanup(service, monkeypatch):
	closing = None
	close_started = asyncio.Event()
	error = RuntimeError("completed provider failure")

	async def stream(*args, **kwargs):
		raise error
		yield Event.done("unreachable")

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)))
	original = runtime._produce_and_verify

	async def fail_before_close(lease):
		nonlocal closing
		outcome = await original(lease)
		closing = asyncio.create_task(runtime.close())
		close_started.set()
		return outcome

	monkeypatch.setattr(runtime, "_produce_and_verify", fail_before_close)
	await runtime.submit_task(contract(), "key")
	caller = asyncio.create_task(runtime.execute_task("task"))
	await asyncio.wait_for(close_started.wait(), 5)
	outcomes = await asyncio.gather(closing, caller, return_exceptions=True)
	assert outcomes == [error, error]
	record = await service.get("task")
	assert record.status == "blocked" and record.attempts[-1].error == str(error)
	assert record.attempts[-1].reconciliation_required and not record.cancellation_requested
	assert not runtime._running
	await runtime.close()


async def test_close_preserves_agent_failure_during_settlement(service, monkeypatch):
	settled, release = asyncio.Event(), asyncio.Event()
	error = RuntimeError("provider failure before settlement")

	async def stream(*args, **kwargs):
		raise error
		yield Event.done("unreachable")

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)))
	original = runtime.service.settle

	async def pause_settlement(lease, reason, settlement):
		record = await original(lease, reason, settlement)
		settled.set()
		await release.wait()
		return record

	monkeypatch.setattr(runtime.service, "settle", pause_settlement)
	await runtime.submit_task(contract(), "key")
	caller = asyncio.create_task(runtime.execute_task("task"))
	await asyncio.wait_for(settled.wait(), 5)
	closing = asyncio.create_task(runtime.close())
	try:
		with pytest.raises(TimeoutError):
			await asyncio.wait_for(asyncio.shield(closing), 0.05)
	finally:
		release.set()
		outcomes = await asyncio.gather(closing, caller, return_exceptions=True)
	assert outcomes == [error, error]
	record = await service.get("task")
	assert record.status == "blocked" and record.attempts[-1].error == str(error)
	assert record.attempts[-1].reconciliation_required and not record.cancellation_requested
	assert not runtime._running
	await runtime.close()


async def test_close_preserves_execution_and_monitor_cleanup_failures(service, monkeypatch):
	started, monitoring = asyncio.Event(), asyncio.Event()
	errors = (RuntimeError("execution cleanup failed"), OSError("monitor cleanup failed"))

	async def stream(*args, **kwargs):
		try:
			started.set()
			await asyncio.Event().wait()
			yield Event.done("unreachable")
		finally:
			raise errors[0]

	async def monitor(lease):
		try:
			monitoring.set()
			await asyncio.Event().wait()
		finally:
			raise errors[1]

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)))
	monkeypatch.setattr(runtime, "_monitor", monitor)
	await runtime.submit_task(contract(), "key")
	caller = asyncio.create_task(runtime.execute_task("task"))
	await asyncio.wait_for(asyncio.gather(started.wait(), monitoring.wait()), 5)
	outcomes = await asyncio.gather(runtime.close(), caller, return_exceptions=True)
	for outcome in outcomes:
		assert isinstance(outcome, ExceptionGroup)
		assert outcome.exceptions == errors
	record = await service.get("task")
	assert record.status == "blocked" and record.attempts[-1].reconciliation_required
	assert not runtime._running
	await runtime.close()


class WaitingModel:
	"""Expose model work and cleanup as separate lifecycle barriers. 用独立屏障区分模型工作与清理。"""

	model = "cancellation-lifecycle"
	tool_name_mapping = None

	def __init__(self):
		self.started = asyncio.Event()
		self.cleaning = asyncio.Event()
		self.release = asyncio.Event()
		self.active = False
		self.closed = False
		self.failure = None

	async def stream(self, messages, tools=None, **kwargs):
		from axc_agent_engine.host import LLMStreamChunk

		self.active = True
		try:
			self.started.set()
			yield LLMStreamChunk(content_delta="working")
			await asyncio.Event().wait()
		finally:
			self.cleaning.set()
			await self.release.wait()
			self.active = False
			if self.failure is not None:
				raise self.failure

	async def close(self):
		self.closed = True


async def compose_host(root, store, model):
	from axc_agent_engine.host import AgentModels, PluginRegistry, ReActPlugin, create_host, task_runtime_plugin

	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	host = create_host(plugin_registry=registry, runtime_plugins=(task_runtime_plugin(resources(store)),))
	path = root / "cancel-agent.yaml"
	path.write_text("name: worker\nplugins:\n  react: {enabled: true}\n")
	await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
	return host


async def add_requirement(tasks):
	from axc_agent_engine.host import RequirementRevision

	await tasks.requirements.create(
		RequirementRevision(scope_id="project", requirement_id="R1", revision=1, source_text="计数必须为正整数。")
	)


async def test_public_cancel_repeat_close_and_restart_preserve_unknown_outcome(tmp_path):
	from axc_agent_engine.host import EffectResolution, SQLiteTaskStore

	store = SQLiteTaskStore(tmp_path / "tasks.sqlite")
	await store.initialize()
	model = WaitingModel()
	host = await compose_host(tmp_path, store, model)
	tasks = host.tasks
	await add_requirement(host.tasks)
	await host.tasks.submit_task(contract(), "root")
	caller = asyncio.create_task(host.tasks.execute_task("task"))
	await asyncio.wait_for(model.started.wait(), 5)
	caller.cancel()
	with pytest.raises(asyncio.CancelledError):
		await caller
	assert model.active and not model.cleaning.is_set()
	record = await host.tasks.get_task("task")
	requested = await host.tasks.cancel_task("task", expected_version=record.state_version, reason="user_stop")
	await asyncio.wait_for(model.cleaning.wait(), 5)
	assert requested.status == "cancel_requested"
	assert await host.tasks.cancel_task("task", expected_version=requested.state_version, reason="again") == requested
	closing = asyncio.create_task(host.close())
	try:
		await asyncio.wait_for(asyncio.shield(closing), 0.05)
		raise AssertionError("Host closed before model cleanup finished")
	except TimeoutError:
		assert model.active
	finally:
		model.release.set()
		await closing
	assert not model.active and not model.closed
	assert not tasks._running
	await host.close()
	reopened = await compose_host(tmp_path, SQLiteTaskStore(store.path), WaitingModel())
	try:
		saved = await reopened.tasks.get_task("task")
		assert saved.status == "blocked" and saved.cancellation_requested
		assert len(saved.attempts) == 1
		attempt = saved.attempts[-1]
		assert attempt.status == "cancelled" and attempt.settlement == "outcome_unknown"
		assert attempt.reconciliation_required and attempt.error == "cancelled_with_unconfirmed_effects"
		assert "user_stop" in [event.reason for event in await reopened.tasks.get_task_events("task")]
		settled = await reopened.tasks.reconcile_effects(
			"task", expected_version=saved.state_version, resolution=EffectResolution.STOP_WITH_KNOWN_EFFECTS
		)
		assert settled.status == "cancelled" and not settled.attempts[-1].reconciliation_required
	finally:
		await reopened.close()


async def test_public_close_keeps_original_model_cleanup_error_and_can_retry(tmp_path):
	from axc_agent_engine.host import SQLiteTaskStore

	store = SQLiteTaskStore(tmp_path / "tasks.sqlite")
	await store.initialize()
	model = WaitingModel()
	model.failure = RuntimeError("controlled model cleanup failure")
	host = await compose_host(tmp_path, store, model)
	tasks = host.tasks
	await add_requirement(host.tasks)
	await host.tasks.submit_task(contract(), "root")
	caller = asyncio.create_task(host.tasks.execute_task("task"))
	await asyncio.wait_for(model.started.wait(), 5)
	closing = asyncio.create_task(host.close())
	await asyncio.wait_for(model.cleaning.wait(), 5)
	model.release.set()
	with pytest.raises(ExceptionGroup) as failure:
		await closing
	assert model.failure in flattened(failure.value)
	with pytest.raises(RuntimeError) as observed:
		await caller
	assert observed.value is model.failure
	assert not model.active and not model.closed and not tasks._running
	record = await host.tasks.get_task("task")
	assert record.status == "blocked" and record.attempts[-1].error == str(model.failure)
	assert record.attempts[-1].reconciliation_required
	await host.close()
	assert await store.read("project", lambda tx: tx.task("task")) == record


def flattened(error):
	if isinstance(error, BaseExceptionGroup):
		return [leaf for inner in error.exceptions for leaf in flattened(inner)]
	return [error]


class PausedClaimStore(PausedTransactionStore):
	async def transact(self, scope_id, operation):
		from axc_agent_engine.host import TaskLease

		result = await self.store.transact(scope_id, operation)
		if isinstance(result, TaskLease):
			self.entered.set()
			await self.release.wait()
		return result


async def test_public_close_joins_committed_claim_without_starting_model(tmp_path):
	from axc_agent_engine.host import SQLiteTaskStore

	backing = SQLiteTaskStore(tmp_path / "tasks.sqlite")
	await backing.initialize()
	store, model = PausedClaimStore(backing), WaitingModel()
	host = await compose_host(tmp_path, store, model)
	tasks = host.tasks
	await add_requirement(tasks)
	await tasks.submit_task(contract(), "root")
	caller = asyncio.create_task(tasks.execute_task("task"))
	await asyncio.wait_for(store.entered.wait(), 5)
	closing = asyncio.create_task(host.close())
	try:
		await asyncio.wait_for(asyncio.shield(closing), 0.05)
		raise AssertionError("Shutdown abandoned the committed claim")
	except TimeoutError:
		assert not model.started.is_set()
	finally:
		store.release.set()
		await closing
	record = await tasks.get_task("task")
	assert await caller == record
	assert record.status == "cancelled" and record.reason == "cancelled_before_execution"
	assert record.attempts[-1].settlement == "known" and not record.attempts[-1].reconciliation_required
	assert not model.started.is_set() and not model.closed and not tasks._running
	assert await SQLiteTaskStore(backing.path).read("project", lambda tx: tx.task("task")) == record


async def test_public_close_reports_real_sqlite_failure_without_false_cancellation(tmp_path, monkeypatch):
	import sqlite3
	from contextlib import closing

	from axc_agent_engine.adapters.storage import sqlite_tasks
	from axc_agent_engine.host import HostActionRequiredError, SQLiteTaskStore

	store, model = SQLiteTaskStore(tmp_path / "tasks.sqlite"), WaitingModel()
	await store.initialize()
	host = await compose_host(tmp_path, store, model)
	tasks = host.tasks
	await add_requirement(tasks)
	await tasks.submit_task(contract(), "root")
	caller = asyncio.create_task(tasks.execute_task("task"))
	await asyncio.wait_for(model.started.wait(), 5)
	before = await tasks.get_task("task")
	with closing(sqlite3.connect(store.path)) as db, db:
		db.execute(
			"CREATE TRIGGER reject_cancel BEFORE UPDATE ON task_records "
			"WHEN json_extract(NEW.value, '$.status') = 'cancel_requested' "
			"BEGIN SELECT RAISE(ABORT, 'cancel persistence failed'); END"
		)
	model.release.set()
	with pytest.raises(ExceptionGroup) as failure:
		await host.close()
	assert any(isinstance(error, HostActionRequiredError) for error in flattened(failure.value))
	with pytest.raises(HostActionRequiredError, match="cancel persistence failed"):
		await caller
	assert await tasks.get_task("task") == before
	assert not model.active and not model.closed and not tasks._running
	with closing(sqlite3.connect(store.path)) as db, db:
		db.execute("DROP TRIGGER reject_cancel")
	await host.close()
	monkeypatch.setattr(sqlite_tasks, "time", SimpleNamespace(time=lambda: before.attempts[-1].lease_until + 1))
	reopened = await compose_host(tmp_path, SQLiteTaskStore(store.path), WaitingModel())
	try:
		await reopened.tasks.recover_tasks()
		record = await reopened.tasks.get_task("task")
		assert record.status == "blocked" and not record.cancellation_requested
		assert record.attempts[-1].status == "interrupted" and record.attempts[-1].reconciliation_required
	finally:
		await reopened.close()


@pytest.mark.parametrize("committed", [False, True])
async def test_public_completion_and_shutdown_follow_committed_outcome(tmp_path, monkeypatch, committed):
	from axc_agent_engine.host import SQLiteTaskStore
	from tests.docs.models import ScriptedModel, tool

	store = SQLiteTaskStore(tmp_path / "tasks.sqlite")
	await store.initialize()
	model = ScriptedModel([[tool("submit_task_result", {"output": {"count": 1}, "completed_requirements": ["R1"]})]])
	host = await compose_host(tmp_path, store, model)
	tasks, entered = host.tasks, asyncio.Event()
	finish = tasks.service.finish_verification

	async def finish_at_barrier(lease, checks):
		if committed:
			await finish(lease, checks)
		entered.set()
		await asyncio.Event().wait()

	monkeypatch.setattr(tasks.service, "finish_verification", finish_at_barrier)
	await add_requirement(tasks)
	await tasks.submit_task(contract(), "root")
	caller = asyncio.create_task(tasks.execute_task("task"))
	await asyncio.wait_for(entered.wait(), 5)
	await host.close()
	record = await caller
	assert record.status == ("accepted" if committed else "blocked")
	assert record.cancellation_requested is not committed
	attempt = record.attempts[-1]
	assert attempt.result.output == {"count": 1}
	assert bool(attempt.verifications) is committed
	assert attempt.reconciliation_required is not committed
	assert not tasks._running and not model.closed
	assert not host.is_run_active(attempt.run_id)
	assert await SQLiteTaskStore(store.path).read("project", lambda tx: tx.task("task")) == record

"""Atomic stop intent and strict versioned cancellation share one command. 原子停止意图与严格版本取消共用同一命令。"""

import asyncio

import pytest

from axc_agent_engine.host import TaskConflictError
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import TaskBinding
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution import AgentTaskExecutor
from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import RequirementService
from axc_agent_engine.plugins.runtime.task_runtime.domain.runtime import TaskRuntime
from axc_agent_engine.plugins.runtime.task_runtime.models import RequirementRevision, SettlementStatus
from tests.task_fixtures import contract
from tests.tasks.test_authority import parent_and_child
from tests.tasks.test_cancellation_race import PausedTransactionStore, add_requirement
from tests.tasks.test_concurrent_stop import ConcurrentModel, compose
from tests.tasks.test_owned_cancellation import verify_candidate
from tests.tasks.test_runtime import resources


@pytest.mark.parametrize("versioned", [False, True])
async def test_stop_intent_uses_current_transaction_while_explicit_version_remains_strict(service, versioned):
	lease, child = await parent_and_child(service)
	await service.submit(child, "child")
	child_lease = await service.claim("child", "owner", 1)
	before = await service.get("task")
	store = PausedTransactionStore(service.store)
	runtime = TaskRuntime(resources(store), AgentTaskExecutor(lambda _: None))
	store.pause_next = True
	request = asyncio.create_task(
		runtime.cancel_task("task", expected_version=before.state_version if versioned else None, reason="user_stop")
	)
	try:
		await asyncio.wait_for(store.entered.wait(), 5)
		for _ in range(5):
			await service.renew(lease)
			await service.renew(child_lease)
	finally:
		store.release.set()
	if versioned:
		with pytest.raises(TaskConflictError) as failure:
			await request
		assert failure.value.code == "revision_conflict"
	else:
		assert (await request).status == "cancel_requested"
	for name in ("task", "child"):
		record = await service.get(name)
		assert record.cancellation_requested is not versioned
		assert record.reason == ("claimed" if versioned else "user_stop" if name == "task" else "parent_cancelled:task")
	await runtime.close()


@pytest.mark.parametrize("terminal", ["accepted", "failed", "cancelled", "superseded"])
async def test_current_stop_confirms_terminal_without_changes_but_versioned_cancel_still_rejects(service, terminal):
	await service.submit(contract(), "root")
	if terminal == "cancelled":
		await service.cancel("task", None, "first_stop")
	elif terminal == "superseded":
		await RequirementService(service.store, "project").revise(
			RequirementRevision(scope_id="project", requirement_id="R1", revision=2, source_text="new"),
			expected_revision=1,
		)
	else:
		lease = await service.claim("task", "owner", 1)
		if terminal == "accepted":
			await verify_candidate(service, lease, True)
		else:
			await service.settle(lease, "real_failure", SettlementStatus.KNOWN)
	before, events = await service.get("task"), await service.events("task")
	assert before.status == terminal
	assert await service.cancel("task", None, "again") == before
	assert await service.events("task") == events
	with pytest.raises(TaskConflictError) as failure:
		await service.cancel("task", before.state_version, "versioned")
	assert failure.value.code == "invalid_transition"


async def test_repeated_current_stop_preserves_unknown_effects_and_original_reason(service):
	await service.submit(contract(), "root")
	lease = await service.claim("task", "owner", 1)
	binding = TaskBinding(contract(), lease, service, "prompt")
	effect_id = await binding.begin_write("external_write", {"value": 1})
	await binding.finish_write(effect_id, False, {"receipt": "unconfirmed"})
	await service.cancel("task", None, "first_stop")
	before = await service.cancel_owned(lease, "execution_cancelled", SettlementStatus.UNKNOWN)
	events = await service.events("task")
	assert await service.cancel("task", None, "second_stop") == before
	assert await service.events("task") == events
	assert before.status == "blocked" and before.attempts[-1].reconciliation_required
	assert before.attempts[-1].effects[0].partial_result == {"receipt": "unconfirmed"}
	assert [event.reason for event in events if event.status == "cancel_requested"] == ["first_stop"]
	assert await service.recover() == []


@pytest.mark.parametrize("version", [True, False, "1", 1.0, -1, 999])
async def test_stop_intent_does_not_accept_invalid_or_stale_explicit_versions(service, version):
	before = await service.submit(contract(), "root")
	with pytest.raises(TaskConflictError) as failure:
		await service.cancel("task", version, "stop")
	assert failure.value.code == "revision_conflict"
	assert await service.get("task") == before


async def test_current_stop_joins_queued_execution_without_stopping_other_work(tmp_path, monkeypatch):
	model = ConcurrentModel(tmp_path, parallel=1)
	host = await compose(tmp_path, model)
	tasks, queued, callers = host.tasks, asyncio.Event(), []
	original = tasks._prepare_dependencies

	async def prepared(task_id):
		record = await original(task_id)
		if task_id == "queued":
			queued.set()
		return record

	monkeypatch.setattr(tasks, "_prepare_dependencies", prepared)
	try:
		await add_requirement(tasks)
		for name in ("active", "queued"):
			await tasks.submit_task(contract(name), name)
		callers.append(asyncio.create_task(tasks.execute_task("active")))
		await asyncio.wait_for(model.started.wait(), 5)
		callers.append(asyncio.create_task(tasks.execute_task("queued")))
		await asyncio.wait_for(queued.wait(), 5)
		record = await tasks.cancel_task("queued", expected_version=None, reason="stop_waiting")
		outcome = (await asyncio.gather(callers[-1], return_exceptions=True))[0]
		assert outcome == record and record.status == "cancelled" and not record.attempts
		assert model.active == 1 and not model.cleanups
	finally:
		model.release.set()
		await host.close()
		await asyncio.gather(*callers, return_exceptions=True)

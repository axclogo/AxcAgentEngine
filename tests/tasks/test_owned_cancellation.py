"""Owned cancellation preserves atomic state and lease authority. 内部取消保留原子状态与租约权限。"""

from types import SimpleNamespace

import pytest

from axc_agent_engine.adapters.storage.task_artifacts import InMemoryTaskArtifactStore
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import TaskBinding
from axc_agent_engine.plugins.runtime.task_runtime.domain.context import ContextBuilder
from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import RequirementService
from axc_agent_engine.plugins.runtime.task_runtime.domain.storage import RecordTransaction
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskConflictError, TaskErrorCode
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	ExecutionPolicy,
	RequirementRevision,
	SettlementStatus,
	TaskLease,
	TaskResult,
	VerificationRecord,
)
from axc_agent_engine.plugins.runtime.task_runtime.verification import result_hash
from tests.task_fixtures import contract


async def claimed(service):
	await service.submit(contract(policy=ExecutionPolicy(max_attempts=2)), "root")
	return await service.claim("task", "owner", 1)


async def submit_candidate(service, lease):
	record = await service.get(lease.task_id)
	prepared = await ContextBuilder(service.store, InMemoryTaskArtifactStore()).build(record, lease)
	await service.attach_context(lease, prepared.manifest)
	result = TaskResult(
		task_id=lease.task_id,
		attempt_id=lease.attempt_id,
		contract_hash=record.contract.digest,
		output={"count": 1},
		completed_requirements=("R1",),
	)
	return await service.submit_result(lease, result)


async def verify_candidate(service, lease, passed):
	await submit_candidate(service, lease)
	record = await service.begin_verification(lease)
	check = VerificationRecord(
		check_id="count",
		verifier_id="test_verifier",
		contract_hash=record.contract.digest,
		result_hash=result_hash(record.attempts[-1].result),
		passed=passed,
		detail="Independent fixture verification / 独立夹具验收",
	)
	return await service.finish_verification(lease, (check,))


def expire_lease(service, record, monkeypatch):
	now = record.attempts[-1].lease_until + 1
	if hasattr(service.store, "_clock"):
		monkeypatch.setattr(service.store, "_clock", lambda: now)
	else:
		from axc_agent_engine.adapters.storage import sqlite_tasks

		monkeypatch.setattr(sqlite_tasks, "time", SimpleNamespace(time=lambda: now))


@pytest.mark.parametrize("stage", ["running", "submitted", "verifying"])
@pytest.mark.parametrize("settlement", [SettlementStatus.KNOWN, SettlementStatus.UNKNOWN])
async def test_owned_active_cancellation_settles_current_record(service, stage, settlement):
	lease = await claimed(service)
	if stage != "running":
		await submit_candidate(service, lease)
	if stage == "verifying":
		await service.begin_verification(lease)
	before = await service.renew(lease)
	assert before.status == stage
	result = await service.cancel_owned(lease, "runtime closing", settlement)
	assert result.status == ("cancelled" if settlement == SettlementStatus.KNOWN else "blocked")
	assert result.cancellation_requested
	assert result.attempts[-1].attempt_id == lease.attempt_id
	assert result.attempts[-1].status == "cancelled"
	assert result.attempts[-1].settlement == settlement
	assert result.attempts[-1].reconciliation_required == (settlement == SettlementStatus.UNKNOWN)
	assert result.attempts[-1].result == before.attempts[-1].result
	events = await service.events("task", before.state_version)
	assert [event.status for event in events] == ["cancel_requested", result.status]
	assert events[0].reason == "runtime closing"
	assert await service.get("task") == result


async def test_owned_cancellation_keeps_existing_request_reason_and_event(service):
	lease = await claimed(service)
	before = await service.get("task")
	requested = await service.cancel("task", before.state_version, "user chose stop")
	original_events = await service.events("task", 0)
	result = await service.cancel_owned(lease, "worker acknowledged", SettlementStatus.UNKNOWN)
	assert result.status == "blocked" and result.cancellation_requested
	events = await service.events("task", 0)
	assert events[:-1] == original_events
	assert events[-2].reason == "user chose stop"
	assert result.state_version == requested.state_version + 1
	assert events[-1].status == "blocked"


@pytest.mark.parametrize("stage", ["accepted", "failed", "cancelled", "superseded", "blocked"])
async def test_owned_settled_record_is_unchanged_even_after_lease_expiry(service, stage, monkeypatch):
	lease = await claimed(service)
	if stage == "accepted":
		before = await verify_candidate(service, lease, True)
	elif stage == "superseded":
		await verify_candidate(service, lease, False)
		await RequirementService(service.store, "project").revise(
			RequirementRevision(scope_id="project", requirement_id="R1", revision=2, source_text="Revised requirement"),
			expected_revision=1,
		)
		before = await service.get("task")
	else:
		if stage == "cancelled":
			record = await service.get("task")
			await service.cancel("task", record.state_version, "explicit stop")
		settlement = SettlementStatus.UNKNOWN if stage == "blocked" else SettlementStatus.KNOWN
		before = await service.settle(lease, "original outcome", settlement)
	assert before.status == stage
	events = await service.events("task", 0)
	expire_lease(service, before, monkeypatch)
	assert await service.cancel_owned(lease, "late shutdown", SettlementStatus.KNOWN) == before
	assert await service.get("task") == before
	assert await service.events("task", 0) == events


async def test_owned_ready_cancellation_does_not_rewrite_finished_attempt(service):
	lease = await claimed(service)
	before = await verify_candidate(service, lease, False)
	assert before.status == "ready" and before.attempts[-1].status == "finished"
	result = await service.cancel_owned(lease, "stop retry queue", SettlementStatus.UNKNOWN)
	assert result.status == "cancelled" and result.cancellation_requested
	assert result.attempts == before.attempts
	assert result.state_version == before.state_version + 1
	assert [event.status for event in await service.events("task", before.state_version)] == ["cancelled"]


@pytest.mark.parametrize("field,value", [("attempt_id", "other-attempt"), ("worker_id", "other-worker"), ("fence", 2)])
async def test_owned_cancellation_rejects_nonowner_without_writes(service, field, value):
	lease = await claimed(service)
	wrong = TaskLease(**{**lease.model_dump(), field: value})
	before, events = await service.get("task"), await service.events("task", 0)
	with pytest.raises(TaskConflictError) as error:
		await service.cancel_owned(wrong, "wrong owner", SettlementStatus.UNKNOWN)
	assert error.value.code == TaskErrorCode.OWNERSHIP_CONFLICT
	assert await service.get("task") == before
	assert await service.events("task", 0) == events


@pytest.mark.parametrize("new_accepted", [False, True])
async def test_old_attempt_cannot_cancel_or_claim_new_attempt_outcome(service, new_accepted):
	old = await claimed(service)
	ready = await verify_candidate(service, old, False)
	new = await service.claim("task", "new-worker", ready.state_version)
	if new_accepted:
		await verify_candidate(service, new, True)
	before, events = await service.get("task"), await service.events("task", 0)
	with pytest.raises(TaskConflictError) as error:
		await service.cancel_owned(old, "old worker closing", SettlementStatus.UNKNOWN)
	assert error.value.code == TaskErrorCode.OWNERSHIP_CONFLICT
	assert await service.get("task") == before
	assert await service.events("task", 0) == events


async def test_owned_active_expired_lease_cannot_cancel(service, monkeypatch):
	lease = await claimed(service)
	before, events = await service.get("task"), await service.events("task", 0)
	expire_lease(service, before, monkeypatch)
	with pytest.raises(TaskConflictError) as error:
		await service.cancel_owned(lease, "expired worker closing", SettlementStatus.UNKNOWN)
	assert error.value.code == TaskErrorCode.OWNERSHIP_CONFLICT
	assert await service.get("task") == before
	assert await service.events("task", 0) == events


async def test_public_cancellation_still_rejects_stale_version_after_renewal(service):
	lease = await claimed(service)
	before = await service.get("task")
	current = await service.renew(lease)
	with pytest.raises(TaskConflictError) as error:
		await service.cancel("task", before.state_version, "stale host command")
	assert error.value.code == TaskErrorCode.REVISION_CONFLICT
	assert await service.get("task") == current


async def test_owned_unknown_write_preserves_receipt_and_blocks_restart(service):
	lease = await claimed(service)
	record = await service.get("task")
	binding = TaskBinding(record.contract, lease, service, "original requirements")
	effect = await binding.begin_write("external_write", {"amount": 7})
	await binding.finish_write(effect, False)
	before = await service.get("task")
	result = await service.cancel_owned(lease, "interrupted external write", SettlementStatus.UNKNOWN)
	assert result.status == "blocked" and result.attempts[-1].reconciliation_required
	assert result.attempts[-1].effects == before.attempts[-1].effects
	assert result.attempts[-1].effects[0].status == "outcome_unknown"
	with pytest.raises(TaskConflictError):
		await service.claim("task", "another-worker", result.state_version)


async def test_owned_known_parent_stays_unknown_until_active_child_settles(service):
	lease = await claimed(service)
	await service.submit(contract("child", parent_task_id="task", parent_attempt_id=lease.attempt_id), "child")
	child_lease = await service.claim("child", "child-worker", 1)
	result = await service.cancel_owned(lease, "parent shutdown", SettlementStatus.KNOWN)
	assert result.status == "blocked" and result.attempts[-1].settlement == SettlementStatus.UNKNOWN
	child = await service.get("child")
	assert child.status == "cancel_requested" and child.cancellation_requested
	assert child.attempts[-1].attempt_id == child_lease.attempt_id
	assert child.reason == "parent_cancelled:task"


async def test_owned_cancel_and_settle_roll_back_together_on_commit_failure(service, monkeypatch):
	lease = await claimed(service)
	before, events = await service.get("task"), await service.events("task", 0)
	original = RecordTransaction.save_task
	observed = []

	def fail_settlement(transaction, record):
		observed.append(record.status)
		if record.status == "blocked":
			raise OSError("settlement write failed")
		original(transaction, record)

	monkeypatch.setattr(RecordTransaction, "save_task", fail_settlement)
	with pytest.raises(OSError, match="settlement write failed"):
		await service.cancel_owned(lease, "shutdown", SettlementStatus.UNKNOWN)
	assert observed == ["cancel_requested", "blocked"]
	assert await service.get("task") == before
	assert await service.events("task", 0) == events

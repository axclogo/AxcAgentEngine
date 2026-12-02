"""Run the same state and recovery cases against both stores. 两种存储共用状态和恢复行为测试。"""

import asyncio

import pytest

from axc_agent_engine.host import ContextManifest, InMemoryTaskStore, SettlementStatus, TaskResult
from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import RequirementService
from axc_agent_engine.plugins.runtime.task_runtime.domain.service import TaskService
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError, TaskErrorCode
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	ExecutionPolicy,
	RequirementRevision,
	TaskStatus,
	VerificationRecord,
)
from axc_agent_engine.plugins.runtime.task_runtime.verification import result_hash
from tests.task_fixtures import contract


async def candidate(service, lease):
	record = await service.get(lease.task_id)
	requirement = await RequirementService(service.store, service.scope_id).get_latest("R1")
	await service.attach_context(
		lease,
		ContextManifest(
			task_id=lease.task_id,
			attempt_id=lease.attempt_id,
			contract_hash=record.contract.digest,
			requirements=(requirement,),
			input_artifacts=(),
			prompt_hash="0" * 64,
			prompt_bytes=100,
		),
	)
	result = TaskResult(
		task_id=lease.task_id,
		attempt_id=lease.attempt_id,
		contract_hash=record.contract.digest,
		output={"count": 1},
		completed_requirements=("R1",),
	)
	await service.submit_result(lease, result)
	return result


async def test_duplicate_submit_and_changed_payload(service):
	first = await service.submit(contract(), "stable-key")
	second = await service.submit(contract(), "stable-key")
	assert first == second
	assert len(await service.list_tasks()) == 1
	with pytest.raises(TaskError) as error:
		await service.submit(contract("different"), "stable-key")
	assert error.value.code == TaskErrorCode.IDEMPOTENCY_CONFLICT


async def test_duplicate_task_id_rolls_back_submission_key(service):
	await service.submit(contract(), "first")
	with pytest.raises(TaskError):
		await service.submit(contract(), "second")
	assert await service.store.transact("project", lambda tx: tx.submission("second")) is None


async def test_claim_competition_has_one_owner(service):
	await service.submit(contract(), "key")
	results = await asyncio.gather(
		service.claim("task", "worker-a", 1),
		service.claim("task", "worker-b", 1),
		return_exceptions=True,
	)
	assert sum(isinstance(result, TaskError) for result in results) == 1
	record = await service.get("task")
	assert record.status == TaskStatus.RUNNING
	assert len(record.attempts) == 1


async def test_result_requires_independent_verification(service):
	await service.submit(contract(), "key")
	lease = await service.claim("task", "worker", 1)
	result = await candidate(service, lease)
	assert (await service.get("task")).status == TaskStatus.SUBMITTED
	await service.begin_verification(lease)
	check = VerificationRecord(
		check_id="count",
		verifier_id="test_verifier",
		contract_hash=result.contract_hash,
		result_hash=result_hash(result),
		passed=True,
		detail="计数检查实际通过",
	)
	accepted = await service.finish_verification(lease, (check,))
	assert accepted.status == TaskStatus.ACCEPTED
	with pytest.raises(TaskError):
		await service.cancel("task", accepted.state_version, "late cancellation")


async def test_false_or_stale_evidence_never_accepts(service):
	await service.submit(contract(), "key")
	lease = await service.claim("task", "worker", 1)
	result = await candidate(service, lease)
	await service.begin_verification(lease)
	check = VerificationRecord(
		check_id="count",
		verifier_id="test_verifier",
		contract_hash=result.contract_hash,
		result_hash="0" * 64,
		passed=True,
		detail="伪造的旧版本证据",
	)
	with pytest.raises(TaskError, match="different result"):
		await service.finish_verification(lease, (check,))
	check = check.model_copy(update={"result_hash": result_hash(result), "passed": False})
	assert (await service.finish_verification(lease, (check,))).status == TaskStatus.FAILED


async def test_cancel_request_requires_settlement(service):
	await service.submit(contract(), "key")
	lease = await service.claim("task", "worker", 1)
	record = await service.get("task")
	cancelled = await service.cancel("task", record.state_version, "user cancelled")
	assert cancelled.status == TaskStatus.CANCEL_REQUESTED
	blocked = await service.settle(lease, "write may have completed", SettlementStatus.UNKNOWN)
	assert blocked.status == TaskStatus.BLOCKED
	with pytest.raises(TaskError):
		await service.claim("task", "new-worker", blocked.state_version)
	final = await service.resolve("task", blocked.state_version, "stop_with_known_effects")
	assert final.status == TaskStatus.CANCELLED


async def test_revision_change_rejects_running_submission(service):
	await service.submit(contract(), "key")
	lease = await service.claim("task", "worker", 1)
	result = await candidate(service, lease)
	await service.begin_verification(lease)
	await RequirementService(service.store, "project").revise(
		RequirementRevision(
			scope_id="project",
			requirement_id="R1",
			revision=2,
			source_text="新需求必须计数为 2。",
		),
		expected_revision=1,
	)
	assert (await service.get("task")).status == TaskStatus.CANCEL_REQUESTED
	with pytest.raises(TaskError, match="outdated"):
		await service.submit_result(lease, result)


async def test_scope_isolation_and_atomic_rollback(service):
	await service.submit(contract(), "key")
	other = TaskService(service.store, "other")
	with pytest.raises(TaskError):
		await other.get("task")

	def abort(tx):
		tx.save_submission("aborted", "task", "digest")
		raise RuntimeError("transaction aborted")

	with pytest.raises(RuntimeError):
		await service.store.transact("project", abort)
	assert await service.store.transact("project", lambda tx: tx.submission("aborted")) is None


async def test_read_mutation_does_not_change_persisted_contract(service):
	initial = contract()
	await service.submit(initial, "key")
	initial.output_schema.clear()
	snapshot = await service.get("task")
	snapshot.contract.output_schema.clear()
	assert (await service.get("task")).contract.output_schema["required"] == ["count"]


async def test_event_cursor_has_no_status_regression(service):
	await service.submit(contract(), "key")
	await service.claim("task", "worker", 1)
	events = await service.events("task", after_sequence=1)
	assert [event.sequence for event in events] == [2]
	assert events[0].status == TaskStatus.RUNNING


async def test_expiry_fences_worker_and_requires_host_reconciliation():
	now = [100.0]
	store = InMemoryTaskStore(clock=lambda: now[0])
	await RequirementService(store, "project").create(
		RequirementRevision(
			scope_id="project",
			requirement_id="R1",
			revision=1,
			source_text="测试需求",
		)
	)
	service = TaskService(store, "project")
	await service.submit(contract(policy=ExecutionPolicy(max_attempts=2, lease_seconds=1)), "key")
	old = await service.claim("task", "worker", 1)
	now[0] = 102.0
	recovered = await service.recover()
	assert recovered[0].status == TaskStatus.BLOCKED
	with pytest.raises(TaskError):
		await service.renew(old)
	ready = await service.resolve("task", recovered[0].state_version, "safe_to_retry")
	new = await service.claim("task", "worker", ready.state_version)
	assert new.fence > old.fence
	with pytest.raises(TaskError):
		await service.renew(old)

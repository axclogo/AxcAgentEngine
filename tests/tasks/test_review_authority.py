"""Regression cases found during the task-kernel review. 任务内核复审发现的权限和结算回归。"""

from types import SimpleNamespace

import pytest

from axc_agent_engine.extensions.errors import ExecutionCancelledError
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import TaskBinding
from axc_agent_engine.plugins.runtime.task_runtime.errors import InvalidTaskError, TaskError
from axc_agent_engine.plugins.runtime.task_runtime.models import ExecutionPolicy, SettlementStatus
from tests.tasks.test_authority import parent_and_child
from tests.tasks.test_runtime import verify_count
from tests.tasks.test_store_service import candidate


async def rejected_write(service):
	lease, _ = await parent_and_child(service, ExecutionPolicy(max_attempts=2))
	record = await service.get("task")
	binding = TaskBinding(record.contract, lease, service, "required")
	effect = await binding.begin_write("external_write", {})
	await binding.finish_write(effect, True)
	await candidate(service, lease)
	record = await service.begin_verification(lease)
	request = SimpleNamespace(
		record=record, check=record.contract.checks[0], requirements=record.attempts[-1].manifest.requirements
	)
	check = (await verify_count(request)).model_copy(update={"passed": False})
	return await service.finish_verification(lease, (check,))


async def test_cancel_cannot_hide_reconciliation_for_rejected_known_write(service):
	record = await rejected_write(service)
	cancelled = await service.cancel("task", record.state_version, "user stopped")
	assert cancelled.status == "blocked"
	assert cancelled.cancellation_requested
	resolved = await service.resolve("task", cancelled.state_version, "stop_with_known_effects")
	assert resolved.status == "cancelled"


async def test_revision_cannot_supersede_rejected_write_before_reconciliation(service):
	from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import RequirementService

	await rejected_write(service)
	requirements = RequirementService(service.store, "project")
	revision = (await requirements.get_latest("R1")).model_copy(update={"revision": 2})
	await requirements.revise(revision, expected_revision=1)
	record = await service.get("task")
	assert record.status == "blocked"
	assert (await service.resolve("task", record.state_version, "stop_with_known_effects")).status == "cancelled"


async def test_child_cannot_register_write_after_parent_failure(service):
	lease, child = await parent_and_child(service)
	await service.submit(child, "child")
	child_lease = await service.claim("child", "worker", 1)
	await service.settle(lease, "parent stopped", SettlementStatus.UNKNOWN)
	binding = TaskBinding(child, child_lease, service, "required")
	with pytest.raises(ExecutionCancelledError, match="parent_cancelled:task"):
		await binding.begin_write("external_write", {})
	assert (await service.get("child")).attempts[-1].effects == ()


async def test_expired_parent_revokes_model_and_delegation_authority():
	from axc_agent_engine.adapters.storage.memory_tasks import InMemoryTaskStore
	from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import RequirementService
	from axc_agent_engine.plugins.runtime.task_runtime.domain.service import TaskService
	from axc_agent_engine.plugins.runtime.task_runtime.models import RequirementRevision

	now = [100.0]
	store = InMemoryTaskStore(clock=lambda: now[0])
	await RequirementService(store, "project").create(
		RequirementRevision(
			scope_id="project",
			requirement_id="R1",
			revision=1,
			source_text="计数必须为正整数。",
		)
	)
	service = TaskService(store, "project")
	_, child = await parent_and_child(service, ExecutionPolicy(lease_seconds=1))
	await service.submit(child, "child")
	now[0] += 0.5
	lease = await service.claim("child", "worker", 1)
	now[0] += 0.6
	with pytest.raises(TaskError):
		await TaskBinding(child, lease, service, "required").guard()
	with pytest.raises(TaskError):
		await service.submit(child.model_copy(update={"task_id": "late"}), "late")


async def test_verification_revalidates_host_records_before_persisting(service):
	lease, _ = await parent_and_child(service)
	await candidate(service, lease)
	record = await service.begin_verification(lease)
	request = SimpleNamespace(
		record=record, check=record.contract.checks[0], requirements=record.attempts[-1].manifest.requirements
	)
	with pytest.raises(InvalidTaskError):
		(await verify_count(request)).model_copy(update={"passed": "false"})
	assert (await service.get("task")).status == "verifying"


async def test_parent_failure_cancels_descendants_and_requires_child_reconciliation_first(service):
	lease, child = await parent_and_child(service, ExecutionPolicy(max_attempts=2))
	await service.submit(child, "child")
	child_lease = await service.claim("child", "worker", 1)
	parent = await service.settle(lease, "parent failed", SettlementStatus.UNKNOWN)
	assert (await service.get("child")).status == "cancel_requested"
	with pytest.raises(TaskError, match="descendants"):
		await service.resolve("task", parent.state_version, "safe_to_retry")
	child = await service.settle(child_lease, "write acknowledgement lost", SettlementStatus.UNKNOWN)
	with pytest.raises(TaskError, match="descendants"):
		await service.resolve("task", parent.state_version, "safe_to_retry")
	await service.resolve("child", child.state_version, "stop_with_known_effects")
	assert (await service.resolve("task", parent.state_version, "safe_to_retry")).status == "ready"


async def test_candidate_cannot_export_an_unrelated_tasks_artifact(service):
	from axc_agent_engine.plugins.runtime.task_runtime.domain.artifacts import artifact_reference
	from tests.tasks.test_protocol_guards import preparation

	lease, manifest = await preparation(service)
	await service.attach_context(lease, manifest)
	from axc_agent_engine.plugins.runtime.task_runtime.models import TaskResult

	ref = artifact_reference(lease.model_copy(update={"task_id": "unrelated"}), b"private data", "text/plain")
	result = TaskResult(
		task_id="task",
		attempt_id=lease.attempt_id,
		contract_hash=manifest.contract_hash,
		output={"count": 1},
		completed_requirements=("R1",),
		artifacts=(ref,),
	)
	with pytest.raises(TaskError, match="authority"):
		await service.submit_result(lease, result)
	assert (await service.get("task")).attempts[-1].result is None


async def test_requirement_change_invalidates_transitive_consumers_of_accepted_results(service):
	from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import RequirementService
	from axc_agent_engine.plugins.runtime.task_runtime.domain.runtime import TaskRuntime
	from axc_agent_engine.plugins.runtime.task_runtime.models import (
		AcceptanceCheck,
		RequirementRef,
		RequirementRevision,
	)
	from tests.task_fixtures import contract
	from tests.tasks.test_runtime import resources
	from tests.tasks.test_runtime_boundaries import executor

	runtime = TaskRuntime(resources(service.store), executor())
	await runtime.submit_task(contract("source"), "source")
	assert (await runtime.execute_task("source")).status == "accepted"
	requirements = RequirementService(service.store, "project")
	await requirements.create(
		RequirementRevision(scope_id="project", requirement_id="R2", revision=1, source_text="消费结果")
	)
	consumer = contract("consumer", dependencies=("source",)).model_copy(
		update={
			"requirements": (RequirementRef(requirement_id="R2", revision=1),),
			"checks": (AcceptanceCheck(check_id="check", verifier_id="test_verifier", requirement_ids=("R2",)),),
		}
	)
	await service.submit(consumer, "consumer")
	await service.claim("consumer", "worker", 1)
	await service.submit(
		consumer.model_copy(update={"task_id": "downstream", "dependencies": ("consumer",)}), "downstream"
	)
	await requirements.revise(
		(await requirements.get_latest("R1")).model_copy(update={"revision": 2}), expected_revision=1
	)
	assert (await service.get("source")).status == "accepted"
	assert (await service.get("consumer")).status == "cancel_requested"
	assert (await service.get("downstream")).status == "superseded"
	for dependency in ("source", "consumer"):
		with pytest.raises(TaskError, match="outdated"):
			await service.submit(consumer.model_copy(update={"task_id": "late", "dependencies": (dependency,)}), "late")
	await runtime.close()

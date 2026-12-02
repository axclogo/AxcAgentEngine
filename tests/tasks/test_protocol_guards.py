"""Reject forged input, ownership and acceptance records. 拒绝伪造输入、执行权和验收记录。"""

import pytest

from axc_agent_engine.plugins.runtime.task_runtime.domain.artifacts import artifact_reference
from axc_agent_engine.plugins.runtime.task_runtime.domain.context import ContextBuilder
from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import RequirementService
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	TaskResult,
	TaskSubmission,
	VerificationRecord,
	WorkspaceRecord,
	WorkspaceSpec,
)
from axc_agent_engine.plugins.runtime.task_runtime.verification import result_hash
from tests.task_fixtures import contract
from tests.tasks.test_runtime import resources
from tests.tasks.test_store_service import candidate


async def preparation(service):
	await service.submit(contract(), "root")
	lease = await service.claim("task", "worker", 1)
	prepared = await ContextBuilder(service.store, resources(service.store).artifacts).build(
		await service.get("task"), lease
	)
	return lease, prepared.manifest


@pytest.mark.parametrize(
	"field,value",
	[
		("task_id", "wrong"),
		("requirements", ()),
		("dependency_contexts", ("0" * 64,)),
		("prompt_bytes", 64001),
	],
)
async def test_manifest_forgery_cannot_replace_required_sources(service, field, value):
	lease, manifest = await preparation(service)
	with pytest.raises(TaskError):
		await service.attach_context(lease, manifest.model_copy(update={field: value}))
	assert (await service.get("task")).attempts[-1].manifest is None
	await service.attach_context(lease, manifest)
	with pytest.raises(TaskError, match="once"):
		await service.attach_context(lease, manifest)


async def test_injected_artifact_is_not_part_of_declared_context(service):
	lease, manifest = await preparation(service)
	ref = artifact_reference(lease, b"invented input", "text/plain")
	with pytest.raises(TaskError, match="input artifacts"):
		await service.attach_context(lease, manifest.model_copy(update={"input_artifacts": (ref,)}))


async def test_results_require_recorded_context_and_exact_execution_identity(service):
	lease, manifest = await preparation(service)
	result = TaskResult(
		task_id="task",
		attempt_id=lease.attempt_id,
		contract_hash=contract().digest,
		output={"count": 1},
		completed_requirements=("R1",),
	)
	with pytest.raises(TaskError, match="context was not recorded"):
		await service.submit_result(lease, result)
	await service.attach_context(lease, manifest)
	for changes in ({"attempt_id": "other"}, {"completed_requirements": ()}, {"output": {"count": "1"}}):
		with pytest.raises(TaskError):
			await service.submit_result(lease, result.model_copy(update=changes))
	foreign = artifact_reference(lease.model_copy(update={"scope_id": "other"}), b"foreign", "text/plain")
	with pytest.raises(TaskError, match="another scope"):
		await service.submit_result(lease, result.model_copy(update={"artifacts": (foreign,)}))
	assert (await service.submit_result(lease, result)).status == "submitted"


async def test_lease_renewal_preserves_owner_and_rejects_foreign_or_cancelled_lease(service):
	lease, _ = await preparation(service)
	before = await service.get("task")
	after = await service.renew(lease)
	assert after.attempts[-1].lease_until >= before.attempts[-1].lease_until
	assert after.state_version == before.state_version + 1
	with pytest.raises(TaskError, match="another scope"):
		await service.renew(lease.model_copy(update={"scope_id": "other"}))
	cancelled = await service.cancel("task", after.state_version, "stop")
	assert await service.cancel("task", cancelled.state_version, "stop") == cancelled
	with pytest.raises(TaskError, match="no longer permits"):
		await service.renew(lease)


async def test_workspace_must_match_pinned_base_and_attach_only_once(service):
	spec = WorkspaceSpec(base_revision="a" * 40, allowed_paths=("src",))
	await service.submit(contract(workspace=spec), "root")
	lease = await service.claim("task", "worker", 1)
	with pytest.raises(TaskError, match="base"):
		await service.attach_workspace(lease, WorkspaceRecord(root="/tmp/work", base_revision="b" * 40))
	workspace = WorkspaceRecord(root="/tmp/work", base_revision=spec.base_revision)
	await service.attach_workspace(lease, workspace)
	with pytest.raises(TaskError, match="once"):
		await service.attach_workspace(lease, workspace)


async def test_batch_scope_and_duplicate_ids_fail_atomically(service):
	item = TaskSubmission(contract=contract(), idempotency_key="first")
	for items in (
		(),
		(item, item),
		(item.model_copy(update={"contract": contract().model_copy(update={"scope_id": "other"})}),),
	):
		with pytest.raises(TaskError):
			await service.submit_many(items)
	with pytest.raises(TaskError, match="another scope"):
		await service.submit(contract().model_copy(update={"scope_id": "other"}), "foreign")
	assert await service.list_tasks() == []


async def test_commands_do_not_bypass_dependencies_or_state_versions(service):
	await service.submit(contract("upstream"), "upstream")
	await service.submit(contract(dependencies=("upstream",)), "root")
	with pytest.raises(TaskError, match="not accepted"):
		await service.claim("task", "worker", 1)
	with pytest.raises(TaskError, match="not waiting"):
		await service.activate("upstream", 1)
	with pytest.raises(TaskError, match="changed"):
		await service.cancel("task", 2, "stale")
	with pytest.raises(ValueError, match="reason"):
		await service.cancel("task", 1, " ")
	for cursor in (-1, True, 1.5):
		with pytest.raises(ValueError):
			await service.events("task", cursor)


async def test_acceptance_requires_every_check_from_its_registered_verifier(service):
	await service.submit(contract(), "root")
	lease = await service.claim("task", "worker", 1)
	result = await candidate(service, lease)
	check = VerificationRecord(
		check_id="count",
		verifier_id="test_verifier",
		contract_hash=result.contract_hash,
		result_hash=result_hash(result),
		passed=True,
		detail="actual check",
	)
	with pytest.raises(TaskError, match="not being verified"):
		await service.finish_verification(lease, (check,))
	await service.begin_verification(lease)
	foreign = artifact_reference(lease.model_copy(update={"scope_id": "other"}), b"evidence", "text/plain")
	for checks in (
		(),
		(check, check),
		(check.model_copy(update={"verifier_id": "model"}),),
		(check.model_copy(update={"evidence": (foreign,)}),),
	):
		with pytest.raises(TaskError):
			await service.finish_verification(lease, checks)
	assert (await service.finish_verification(lease, (check,))).status == "accepted"


async def test_requirement_records_and_contracts_cannot_be_rewritten(service):
	requirements = RequirementService(service.store, "project")
	original = await requirements.get_latest("R1")
	with pytest.raises(TaskError, match="already exists"):
		await requirements.create(original)
	with pytest.raises(TaskError, match="Initial requirement"):
		await requirements.create(original.model_copy(update={"revision": 2}))
	record = await service.submit(contract(), "root")
	changed = record.model_copy(
		update={"state_version": 2, "contract": contract().model_copy(update={"objective": "rewrite"})}
	)
	with pytest.raises(TaskError, match="immutable"):
		await service.store.transact("project", lambda tx: tx.save_task(changed))
	with pytest.raises(TaskError, match="another scope"):
		await service.store.transact("other", lambda tx: tx.save_task(record))


async def test_parent_cannot_accept_while_required_child_is_unaccepted(service):
	from tests.tasks.test_authority import parent_and_child

	lease, child = await parent_and_child(service)
	await service.submit(child, "child")
	result = await candidate(service, lease)
	await service.begin_verification(lease)
	check = VerificationRecord(
		check_id="count",
		verifier_id="test_verifier",
		contract_hash=result.contract_hash,
		result_hash=result_hash(result),
		passed=True,
		detail="Parent result alone looks correct",
	)
	with pytest.raises(TaskError, match="child or dependency is not accepted"):
		await service.finish_verification(lease, (check,))
	assert (await service.get("task")).status == "verifying"

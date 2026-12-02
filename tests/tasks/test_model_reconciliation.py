"""Model reconciliation preserves observed effects and authority. 模型核对保留实际效果及权限边界。"""

from dataclasses import replace

import pytest

from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import TaskBinding
from axc_agent_engine.plugins.runtime.task_runtime.domain.effects import begin_effect
from axc_agent_engine.plugins.runtime.task_runtime.domain.observations import finish_read, start_read
from axc_agent_engine.plugins.runtime.task_runtime.domain.reconciliation import (
	apply_reconciliation,
	unknown_writes,
	validate_reconciliation,
)
from axc_agent_engine.plugins.runtime.task_runtime.errors import CorrectableTaskError, TaskError
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	ExecutionPolicy,
	ReconciliationApproval,
	ReconciliationProposal,
	SettlementStatus,
)
from axc_agent_engine.plugins.runtime.task_runtime.schema import canonical_json
from tests.task_fixtures import contract


async def setup_tree(service):
	parent = contract("parent", policy=ExecutionPolicy(max_attempts=2))
	await service.submit(parent, "parent")
	lease = await service.claim("parent", "worker", 1)
	child = contract(
		"child", parent_task_id="parent", parent_attempt_id=lease.attempt_id, policy=ExecutionPolicy(max_attempts=2)
	)
	await service.submit(child, "child")
	child_lease = await service.claim("child", "child-worker", 1)
	binding = TaskBinding(parent, lease, service, "")
	return binding, child_lease


async def block_child(service, child_lease):
	effect = await service.store.transact(
		service.scope_id,
		lambda tx: begin_effect(tx, child_lease, "write", {"value": "完整原始参数", "nested": [1, {"x": True}]}),
	)
	await service.settle(child_lease, "disconnected", SettlementStatus.UNKNOWN)
	return effect


async def observe(binding, call_id="read", success=True):
	store, scope = binding.service.store, binding.lease.scope_id
	await store.transact(scope, lambda tx: start_read(tx, binding, (call_id, "read_external", {"key": "delivery"})))
	return await store.transact(
		scope, lambda tx: finish_read(tx, binding, call_id, (success, {"exists": False}, "External delivery is absent"))
	)


async def proposal(service, effect, **changes):
	record = await service.get("child")
	data = {
		"task_id": "child",
		"expected_version": record.state_version,
		"resolution": "safe_to_retry",
		"evidence": [{"tool_call_id": "read", "finding": "Read the external ledger; no effect was applied"}],
		"effects": [{"effect_id": effect.effect_id, "observed": "not_applied"}],
		**changes,
	}
	return ReconciliationProposal.model_validate_json(canonical_json(data))


async def apply(binding, request, approval=None):
	return await binding.service.store.transact(
		binding.lease.scope_id,
		lambda tx: apply_reconciliation(
			tx, binding, request, approval or ReconciliationApproval(status="not_required")
		),
	)


@pytest.mark.parametrize(
	"resolution,observed,status",
	[
		("safe_to_retry", "not_applied", "ready"),
		("stop_with_known_effects", "applied", "failed"),
	],
)
async def test_valid_reconciliation_is_immutable_and_does_not_use_host_resolve(
	service, monkeypatch, resolution, observed, status
):
	binding, child_lease = await setup_tree(service)
	effect = await block_child(service, child_lease)
	await observe(binding)
	request = await proposal(
		service, effect, resolution=resolution, effects=[{"effect_id": effect.effect_id, "observed": observed}]
	)
	before = await service.get("child")
	assert unknown_writes(before)[0]["arguments"] == effect.arguments
	monkeypatch.setattr(service, "resolve", lambda *args: pytest.fail("host resolve must not be called"))
	result = await apply(binding, request, ReconciliationApproval(status="approved", request_id="approval-1"))
	assert result.status == status
	assert result.reason == f"model_reconciled:{resolution}"
	receipt = result.attempts[-1].reconciliation
	assert receipt.reconciled_by_attempt_id == binding.lease.attempt_id
	assert receipt.reconciled_by_task_id == "parent"
	assert receipt.approval.request_id == "approval-1"
	assert receipt.observations[0].result == {"exists": False}
	assert receipt.created_at > 0 and not result.attempts[-1].reconciliation_required
	assert result.attempts[-1].effects == before.attempts[-1].effects
	assert (await service.events("child"))[-1].reason == result.reason
	mutated = result.attempts[-1].model_copy(update={"reconciliation": None})
	with pytest.raises(TaskError, match="immutable"):
		await service.store.transact(
			service.scope_id,
			lambda tx: tx.save_task(
				result.model_copy(update={"attempts": (mutated,), "state_version": result.state_version + 1})
			),
		)


@pytest.mark.parametrize("fault", ["missing", "failed", "before_blocked", "write_call", "other_attempt"])
async def test_evidence_must_be_actual_successful_current_read_after_block(service, fault):
	binding, child_lease = await setup_tree(service)
	if fault == "before_blocked":
		await observe(binding)
	effect = await block_child(service, child_lease)
	if fault == "failed":
		await observe(binding, success=False)
	elif fault == "other_attempt":
		await observe(binding)
		binding = replace(binding, lease=binding.lease.model_copy(update={"attempt_id": "other"}))
	elif fault == "write_call":
		await service.store.transact(service.scope_id, lambda tx: begin_effect(tx, binding.lease, "not_readonly", {}))
	before = await service.get("child")
	with pytest.raises((CorrectableTaskError, TaskError)):
		await apply(binding, await proposal(service, effect))
	assert await service.get("child") == before


@pytest.mark.parametrize(
	"changes,match",
	[
		({"effects": []}, "every unknown"),
		({"expected_version": 1}, "version"),
		({"evidence": [{"tool_call_id": "read", "finding": "x"}] * 2}, "unique"),
	],
)
async def test_rejected_proposal_leaves_no_writes(service, changes, match):
	binding, lease = await setup_tree(service)
	effect = await block_child(service, lease)
	await observe(binding)
	before = await service.list_tasks()
	with pytest.raises(CorrectableTaskError, match=match):
		await apply(binding, await proposal(service, effect, **changes))
	assert await service.list_tasks() == before


@pytest.mark.parametrize("observed", ["applied", "partial"])
async def test_retry_cannot_repeat_observed_effects(service, observed):
	binding, lease = await setup_tree(service)
	effect = await block_child(service, lease)
	await observe(binding)
	with pytest.raises(CorrectableTaskError, match="not_applied"):
		await apply(
			binding, await proposal(service, effect, effects=[{"effect_id": effect.effect_id, "observed": observed}])
		)


@pytest.mark.parametrize("target", ["child", "parent", "sibling"])
async def test_reconciliation_never_crosses_descendant_authority(service, target):
	parent, lease = await setup_tree(service)
	await service.submit(
		contract("sibling", parent_task_id="parent", parent_attempt_id=parent.lease.attempt_id), "sibling"
	)
	binding = TaskBinding((await service.get("child")).contract, lease, service, "")
	request = ReconciliationProposal(
		task_id=target,
		expected_version=(await service.get(target)).state_version,
		resolution="stop_with_known_effects",
		evidence=({"tool_call_id": "read", "finding": "checked"},),
		effects=(),
	)
	with pytest.raises(CorrectableTaskError, match="itself|descendants"):
		await apply(binding, request)


async def test_unsettled_descendants_are_listed_before_parent(service):
	binding, lease = await setup_tree(service)
	await service.submit(contract("grandchild", parent_task_id="child", parent_attempt_id=lease.attempt_id), "grand")
	grand = await service.claim("grandchild", "grand-worker", 1)
	await service.store.transact(service.scope_id, lambda tx: begin_effect(tx, grand, "write", {}))
	await service.settle(grand, "disconnect", SettlementStatus.UNKNOWN)
	effect = await block_child(service, lease)
	await observe(binding)
	with pytest.raises(CorrectableTaskError, match="grandchild"):
		await apply(binding, await proposal(service, effect))


async def test_reconciliation_preflight_is_read_only(service):
	binding, lease = await setup_tree(service)
	effect = await block_child(service, lease)
	await observe(binding)
	request = await proposal(service, effect)
	before = await service.list_tasks()
	await service.store.transact(service.scope_id, lambda tx: validate_reconciliation(tx, binding, request))
	assert await service.list_tasks() == before


async def test_every_effect_exactly_once_and_no_forged_ids(service):
	binding, lease = await setup_tree(service)
	other = await service.store.transact(service.scope_id, lambda tx: begin_effect(tx, lease, "write_two", {}))
	effect = await block_child(service, lease)
	await observe(binding)
	for effects in [
		[{"effect_id": effect.effect_id, "observed": "not_applied"}],
		[{"effect_id": effect.effect_id, "observed": "not_applied"}] * 2,
		[
			{"effect_id": "invented", "observed": "not_applied"},
			{"effect_id": other.effect_id, "observed": "not_applied"},
		],
	]:
		with pytest.raises(CorrectableTaskError, match="exactly once"):
			await apply(binding, await proposal(service, effect, effects=effects))


async def test_finished_read_evidence_cannot_be_rewritten(service):
	binding, lease = await setup_tree(service)
	await block_child(service, lease)
	await observe(binding)
	items = await service.store.transact(
		service.scope_id, lambda tx: tx.read_observations("parent", binding.lease.attempt_id)
	)
	changed = items[0].model_copy(update={"result": {"fake": True}})
	with pytest.raises(TaskError, match="Read evidence"):
		await service.store.transact(
			service.scope_id, lambda tx: tx.save_read_observation("parent", binding.lease.attempt_id, changed)
		)


async def test_read_evidence_does_not_invalidate_task_versions_or_events(service):
	binding, lease = await setup_tree(service)
	effect = await block_child(service, lease)
	before = await service.list_tasks()
	events = await service.events("parent")
	await observe(binding)
	assert await service.list_tasks() == before
	assert await service.events("parent") == events
	assert (await apply(binding, await proposal(service, effect))).status == "ready"


async def test_read_evidence_survives_new_service_and_store_handle(service, tmp_path):
	from axc_agent_engine.adapters.storage.sqlite_tasks import SQLiteTaskStore
	from axc_agent_engine.plugins.runtime.task_runtime.domain.service import TaskService

	binding, lease = await setup_tree(service)
	effect = await block_child(service, lease)
	await observe(binding)
	store = service.store
	if isinstance(store, SQLiteTaskStore):
		store = SQLiteTaskStore(tmp_path / "tasks.sqlite")
		await store.initialize()
	restarted = TaskService(store, service.scope_id)
	binding = replace(binding, service=restarted)
	assert (await apply(binding, await proposal(restarted, effect))).status == "ready"


async def test_cross_scope_task_is_invisible_to_reconciliation(service):
	from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import RequirementService
	from axc_agent_engine.plugins.runtime.task_runtime.domain.service import TaskService

	original = await RequirementService(service.store, service.scope_id).get_latest("R1")
	await RequirementService(service.store, "foreign").create(original.model_copy(update={"scope_id": "foreign"}))
	foreign = TaskService(service.store, "foreign")
	await foreign.submit(contract("foreign-task").model_copy(update={"scope_id": "foreign"}), "foreign")
	binding, lease = await setup_tree(service)
	effect = await block_child(service, lease)
	await observe(binding)
	with pytest.raises(CorrectableTaskError, match="does not exist in this scope"):
		await apply(binding, await proposal(service, effect, task_id="foreign-task"))
	assert (await foreign.get("foreign-task")).status == "ready"


async def test_safe_retry_preserves_cancellation_and_known_writes(service):
	from axc_agent_engine.plugins.runtime.task_runtime.domain.effects import finish_effect

	binding, lease = await setup_tree(service)
	known = await service.store.transact(service.scope_id, lambda tx: begin_effect(tx, lease, "known_write", {}))
	await service.store.transact(service.scope_id, lambda tx: finish_effect(tx, lease, known.effect_id, (True, None)))
	effect = await block_child(service, lease)
	await observe(binding)
	with pytest.raises(CorrectableTaskError, match="Known writes"):
		await apply(binding, await proposal(service, effect))
	record = await service.get("child")
	await service.cancel("child", record.state_version, "user stop")
	result = await apply(binding, await proposal(service, effect, resolution="stop_with_known_effects"))
	assert result.status == "cancelled" and not result.attempts[-1].reconciliation_required


async def test_root_run_is_claimed_once_and_expiry_does_not_restart_it(service):
	from axc_agent_engine.plugins.runtime.task_runtime.domain.reconciliation_run import start_run

	await service.submit(contract(), "root")
	lease = await service.claim("task", "worker", 1)
	await block_child(service, lease)
	first = await service.store.transact(service.scope_id, lambda tx: start_run(tx, "task", "reconciler"))
	assert first is not None
	assert await service.store.transact(service.scope_id, lambda tx: start_run(tx, "task", "other")) is None

	def expire(tx):
		tx.now = first.reconciliation_runs[-1].expires_at + 1
		return start_run(tx, "task", "restarted")

	assert await service.store.transact(service.scope_id, expire) is None
	record = await service.get("task")
	assert len(record.reconciliation_runs) == 1
	assert record.reconciliation_runs[0].status == "no_conclusion"
	assert record.reason == "核对运行未给出结论" and record.status == "blocked"

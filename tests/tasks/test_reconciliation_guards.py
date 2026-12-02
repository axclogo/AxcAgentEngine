"""Revision and reconciliation cannot erase uncertain effects. 需求变更和核对不能抹除未知效果。"""

import pytest

from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import TaskBinding
from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import RequirementService
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError
from axc_agent_engine.plugins.runtime.task_runtime.models import Constraint, SettlementStatus
from tests.task_fixtures import contract
from tests.tasks.test_authority import parent_and_child


async def test_revision_supersedes_ready_but_retains_unknown_and_requested_cancellation(service):
	requirements = RequirementService(service.store, "project")
	original = await requirements.get_latest("R1")
	for name in ("ready", "unknown", "cancelled", "terminal"):
		await service.submit(contract(name), name)
	for name in ("unknown", "cancelled"):
		lease = await service.claim(name, "worker", 1)
		if name == "unknown":
			await service.settle(lease, "lost acknowledgement", SettlementStatus.UNKNOWN)
		else:
			await service.cancel(name, 2, "stop")
	await service.cancel("terminal", 1, "never started")
	await requirements.revise(original.model_copy(update={"revision": 2}), expected_revision=1)
	assert (await service.get("ready")).status == "superseded"
	assert (await service.get("unknown")).status == "blocked"
	assert (await service.get("unknown")).cancellation_requested
	assert (await service.get("cancelled")).status == "cancel_requested"
	assert (await service.get("terminal")).status == "cancelled"


async def test_unresolved_or_duplicate_constraints_prevent_dispatch(service):
	requirements = RequirementService(service.store, "project")
	original = await requirements.get_latest("R1")
	c = Constraint(constraint_id="C", text="guard")
	with pytest.raises(TaskError, match="Duplicate"):
		await service.submit(contract(constraints=(c, c)), "duplicate")
	await requirements.revise(
		original.model_copy(update={"revision": 2, "unresolved": ("which database?",)}), expected_revision=1
	)
	ref = contract().requirements[0].model_copy(update={"revision": 2})
	with pytest.raises(TaskError, match="Resolve requirement"):
		await service.submit(contract().model_copy(update={"requirements": (ref,)}), "unresolved")


async def test_reconciliation_enforces_version_state_resolution_and_budget(service):
	await service.submit(contract(), "root")
	with pytest.raises(TaskError, match="not awaiting"):
		await service.resolve("task", 1, "safe_to_retry")
	lease = await service.claim("task", "worker", 1)
	blocked = await service.settle(lease, "interrupted", SettlementStatus.UNKNOWN)
	with pytest.raises(TaskError, match="changed"):
		await service.resolve("task", 1, "safe_to_retry")
	with pytest.raises(TaskError, match="Unknown reconciliation"):
		await service.resolve("task", blocked.state_version, "assume_success")
	with pytest.raises(TaskError, match="budget exhausted"):
		await service.resolve("task", blocked.state_version, "safe_to_retry")
	final = await service.resolve("task", blocked.state_version, "stop_with_known_effects")
	assert final.status == "failed"
	with pytest.raises(TaskError, match="no longer executing"):
		await service.settle(lease, "late response", SettlementStatus.KNOWN)


async def test_children_cannot_start_after_parent_stops_and_effect_ids_cannot_be_invented(service):
	lease, child = await parent_and_child(service)
	binding = TaskBinding(contract(), lease, service, "required")
	with pytest.raises(TaskError):
		await binding.finish_write("invented", True)
	await service.settle(lease, "failed before delegation", SettlementStatus.KNOWN)
	with pytest.raises(TaskError, match="running parent"):
		await service.submit(child, "late-child")

"""Delegation budgets and inherited authority cannot be widened. 委派预算与继承权限不能扩大。"""

import pytest

from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import RequirementService
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	Constraint,
	ExecutionPolicy,
	RequirementRef,
	RequirementRevision,
	WorkspaceSpec,
)
from tests.task_fixtures import contract, submitted_event


async def parent_and_child(service, policy=None):
	root = contract().model_copy(update={"policy": policy or ExecutionPolicy()})
	await service.submit(root, "root")
	lease = await service.claim("task", "worker", 1)
	child = contract("child").model_copy(
		update={
			"parent_task_id": "task",
			"parent_attempt_id": lease.attempt_id,
			"policy": root.policy,
		}
	)
	return lease, child


@pytest.mark.parametrize(
	"field", ["max_attempts", "max_children", "max_total_tasks", "max_depth", "execution_timeout_seconds"]
)
async def test_children_cannot_increase_parent_budgets(service, field):
	_, child = await parent_and_child(service)
	policy = child.policy.model_copy(update={field: getattr(child.policy, field) + 1})
	with pytest.raises(TaskError, match="increase"):
		await service.submit(child.model_copy(update={"policy": policy}), "child")
	assert len(await service.list_tasks()) == 1


@pytest.mark.parametrize(
	"policy", [ExecutionPolicy(max_children=0), ExecutionPolicy(max_total_tasks=1), ExecutionPolicy(max_depth=1)]
)
async def test_exhausted_tree_budgets_do_not_create_children(service, policy):
	_, child = await parent_and_child(service, policy)
	with pytest.raises(TaskError, match="exhausted"):
		await service.submit(child, "child")
	assert len(await service.list_tasks()) == 1


async def test_child_cannot_depend_on_ancestor_or_unrelated_root(service):
	_, child = await parent_and_child(service)
	await service.submit(contract("unrelated"), "unrelated")
	with pytest.raises(TaskError, match="ancestor"):
		await service.submit(child.model_copy(update={"dependencies": ("task",)}), "cycle")
	with pytest.raises(TaskError, match="outside inherited"):
		await service.submit(child.model_copy(update={"dependencies": ("unrelated",)}), "unrelated-child")


async def test_child_cannot_change_requirement_or_parent_attempt(service):
	_, child = await parent_and_child(service)
	with pytest.raises(TaskError, match="outdated parent attempt"):
		await service.submit(child.model_copy(update={"parent_attempt_id": "old"}), "stale")
	await RequirementService(service.store, "project").create(
		RequirementRevision(
			scope_id="project",
			requirement_id="R2",
			revision=1,
			source_text="另一需求",
		)
	)
	check = child.checks[0].model_copy(update={"requirement_ids": ("R2",)})
	with pytest.raises(TaskError, match="come from the parent"):
		await service.submit(
			child.model_copy(
				update={
					"requirements": (RequirementRef(requirement_id="R2", revision=1),),
					"checks": (check,),
				}
			),
			"outside-requirement",
		)


async def test_child_cannot_drop_parent_constraint_or_broaden_workspace(service):
	spec = WorkspaceSpec(base_revision="a" * 40, allowed_paths=("src",))
	constraint = Constraint(constraint_id="C1", text="不要删除")
	root = contract().model_copy(update={"workspace": spec, "constraints": (constraint,)})
	await service.submit(root, "root")
	lease = await service.claim("task", "worker", 1)
	child = contract("child").model_copy(update={"parent_task_id": "task", "parent_attempt_id": lease.attempt_id})
	with pytest.raises(TaskError, match="drop inherited"):
		await service.submit(child, "missing-constraint")
	child = child.model_copy(update={"constraints": (constraint,)})
	with pytest.raises(TaskError, match="broaden"):
		await service.submit(
			child.model_copy(update={"workspace": spec.model_copy(update={"allowed_paths": (".",)})}), "escape"
		)
	with pytest.raises(TaskError, match="pinned base"):
		await service.submit(
			child.model_copy(update={"workspace": spec.model_copy(update={"base_revision": "b" * 40})}), "base"
		)
	await service.submit(child.model_copy(update={"workspace": spec}), "correct")


async def test_requirement_revision_cancels_descendants_and_preserves_unknown_effects(service):
	_, child = await parent_and_child(service)
	await service.submit(child, "child")
	await service.claim("child", "worker", 1)
	requirements = RequirementService(service.store, "project")
	revision = RequirementRevision(scope_id="project", requirement_id="R1", revision=2, source_text="新版")
	await requirements.revise(revision, expected_revision=1)
	assert (await service.get("task")).cancellation_requested
	assert (await service.get("child")).cancellation_requested
	with pytest.raises(TaskError, match="changed concurrently"):
		await requirements.revise(revision, expected_revision=1)
	with pytest.raises(TaskError, match="increment"):
		await requirements.revise(revision, expected_revision=2)
	assert (await requirements.get_latest("R1")).revision == 2


async def test_child_inputs_are_limited_to_inherited_and_accepted_results(service):
	from types import SimpleNamespace

	from axc_agent_engine.plugins.runtime.task_runtime.domain.artifacts import artifact_reference
	from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import current_binding
	from axc_agent_engine.plugins.runtime.task_runtime.domain.execution import AgentTaskExecutor
	from axc_agent_engine.plugins.runtime.task_runtime.domain.runtime import TaskRuntime
	from tests.tasks.test_runtime import resources

	async def stream(*args, **kwargs):
		binding = current_binding()
		ref = await runtime.publish_artifact(binding.lease, b"accepted", "text/plain")
		yield await submitted_event(
			{
				"output": {"count": 1},
				"completed_requirements": ["R1"],
				"artifacts": [ref.model_dump(mode="json")],
			}
		)

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)))
	await runtime.submit_task(contract("upstream"), "upstream")
	upstream = await runtime.execute_task("upstream")
	ref = upstream.attempts[-1].result.artifacts[0]
	await service.submit(contract(dependencies=("upstream",)), "root")
	lease = await service.claim("task", "worker", 1)
	child = contract(
		"child", parent_task_id="task", parent_attempt_id=lease.attempt_id, dependencies=("upstream",), inputs=(ref,)
	)
	await runtime.submit_task(child, "child")
	accepted = await runtime.execute_task("child")
	child_ref = accepted.attempts[-1].result.artifacts[0]
	await runtime.submit_task(child.model_copy(update={"task_id": "next", "inputs": (child_ref,)}), "next")
	forged = artifact_reference(lease.model_copy(update={"task_id": "unrelated"}), b"secret", "text/plain")
	with pytest.raises(TaskError, match="outside inherited authority"):
		await service.submit(child.model_copy(update={"task_id": "escape", "inputs": (forged,)}), "escape")
	await runtime.close()

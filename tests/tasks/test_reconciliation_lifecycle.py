"""Reconciliation fencing, shutdown and durable evidence boundaries. 核对隔离、关闭及持久证据边界。"""

import asyncio

import pytest

from axc_agent_engine.extensions.run_request import RunOptions
from axc_agent_engine.host import (
	CorrectableTaskError,
	ExecutionPolicy,
	ExecutionTimeoutError,
	ReconciliationApproval,
	TaskRunIdentity,
	WorkspaceSpec,
)
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import bind_task
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution import AgentTaskExecutor
from axc_agent_engine.plugins.runtime.task_runtime.domain.observations import finish_read, start_read
from axc_agent_engine.plugins.runtime.task_runtime.domain.reconciliation_run import (
	RootReconciler,
	finish_run,
	start_run,
)
from axc_agent_engine.plugins.runtime.task_runtime.domain.reconciliation_tool import reconcile, reconciliation_binding
from axc_agent_engine.plugins.runtime.task_runtime.errors import InvalidTaskError, TaskError
from axc_agent_engine.plugins.runtime.task_runtime.models import WorkspaceRecord
from tests.task_fixtures import contract
from tests.tasks.test_model_reconciliation import apply, block_child, observe, proposal, setup_tree


async def blocked_root(service, policy=None):
	await service.submit(
		contract(
			policy=policy or ExecutionPolicy(max_attempts=2),
			workspace=WorkspaceSpec(base_revision="a" * 40, allowed_paths=("src",)),
		),
		"root",
	)
	lease = await service.claim("task", "worker", 1)
	await service.attach_workspace(lease, WorkspaceRecord(root="/private/test-workspace", base_revision="a" * 40))
	await block_child(service, lease)
	return await service.get("task")


async def test_root_binding_is_read_only_and_fenced_after_no_conclusion(service):
	await blocked_root(service)
	started = await service.store.transact(service.scope_id, lambda tx: start_run(tx, "task", "reconciler"))
	runner = RootReconciler(service, "reconciler", None)
	binding = runner._binding(started)
	assert binding.workspace.root == "/private/test-workspace"
	assert "/private/test-workspace" not in binding.required_prompt
	await binding.guard()
	with pytest.raises(TaskError, match="cannot execute writes"):
		await binding.begin_write("unexpected", {})
	await service.store.transact(service.scope_id, lambda tx: finish_run(tx, "task", binding.reconciliation_run_id, ""))
	with pytest.raises(TaskError, match="no longer authorized"):
		await binding.guard()


async def test_root_scope_cannot_be_extended_to_descendants(service):
	from axc_agent_engine.host import ReconciliationProposal
	from axc_agent_engine.plugins.runtime.task_runtime.domain.reconciliation import check_target

	binding, lease = await setup_tree(service)
	await block_child(service, lease)
	await block_child(service, binding.lease)
	started = await service.store.transact(service.scope_id, lambda tx: start_run(tx, "parent", "reconciler"))
	root = RootReconciler(service, "reconciler", None)._binding(started)
	request = ReconciliationProposal(
		task_id="child",
		expected_version=1,
		resolution="stop_with_known_effects",
		evidence=({"tool_call_id": "read", "finding": "result"},),
		effects=(),
	)
	with pytest.raises(CorrectableTaskError, match="only reconcile its root"):
		await service.store.transact(service.scope_id, lambda tx: check_target(tx, root, request))


async def test_root_context_overflow_records_failure_without_running_model(service):
	record = await blocked_root(service, ExecutionPolicy(required_input_bytes=1))

	async def execute(binding):
		pytest.fail("Oversized required context must not reach the model")

	runner = RootReconciler(service, "reconciler", execute)
	with pytest.raises(TaskError, match="byte budget"):
		await runner.run(record)
	stored = await service.get("task")
	assert stored.status == "blocked" and stored.reason == "核对运行未给出结论"
	assert "byte budget" in stored.reconciliation_runs[-1].error


async def test_root_shutdown_joins_run_and_persists_no_conclusion(service):
	record = await blocked_root(service)
	entered = asyncio.Event()

	async def execute(binding):
		entered.set()
		await asyncio.Event().wait()

	runner = RootReconciler(service, "reconciler", execute)
	operation = asyncio.create_task(runner.run(record))
	await entered.wait()
	await runner.close()
	with pytest.raises(asyncio.CancelledError):
		await operation
	assert (await service.get("task")).reconciliation_runs[-1].error == "CancelledError"
	assert not runner._runs


async def test_cancelled_root_cleanup_failure_is_not_swallowed(service):
	record = await blocked_root(service)
	entered = asyncio.Event()

	async def execute(binding):
		try:
			entered.set()
			await asyncio.Event().wait()
		finally:
			raise ValueError("cleanup failed")

	runner = RootReconciler(service, "reconciler", execute)
	operation = asyncio.create_task(runner.run(record))
	await entered.wait()
	with pytest.raises(ValueError, match="cleanup failed"):
		await runner.close()
	with pytest.raises(ValueError, match="cleanup failed"):
		await operation
	assert (await service.get("task")).reconciliation_runs[-1].error == "cleanup failed"


async def test_read_evidence_ids_and_completed_results_are_immutable(service):
	binding, lease = await setup_tree(service)
	await block_child(service, lease)
	item = await observe(binding)
	with pytest.raises(CorrectableTaskError, match="already used"):
		await service.store.transact(service.scope_id, lambda tx: start_read(tx, binding, ("read", "read", {})))
	with pytest.raises(TaskError, match="already completed"):
		await service.store.transact(service.scope_id, lambda tx: finish_read(tx, binding, "read", (True, {}, "")))
	with pytest.raises(TaskError, match="no execution identity"):
		await service.store.transact(service.scope_id, lambda tx: tx.save_read_observation("parent", "forged", item))


async def test_retry_budget_and_cancellation_remain_authoritative(service):
	binding, lease = await setup_tree(service)
	effect = await block_child(service, lease)
	await observe(binding)
	ready = await apply(binding, await proposal(service, effect))
	second = await service.claim("child", "worker2", ready.state_version)
	effect = await block_child(service, second)
	await observe(binding, "read2")
	request = await proposal(service, effect, evidence=[{"tool_call_id": "read2", "finding": "absent"}])
	with pytest.raises(CorrectableTaskError, match="budget exhausted"):
		await apply(binding, request)
	record = await service.get("child")
	await service.cancel("child", record.state_version, "user stop")
	request = request.model_copy(update={"expected_version": (await service.get("child")).state_version})
	with pytest.raises(CorrectableTaskError, match="Cancellation is pending"):
		await apply(binding, request)


def test_approval_receipts_require_consistent_request_identity():
	for args in [{"status": "approved"}, {"status": "not_required", "request_id": "unexpected"}]:
		with pytest.raises(InvalidTaskError, match="request ID"):
			ReconciliationApproval(**args)


async def test_task_options_reject_wrong_type_and_identity_override():
	identity = TaskRunIdentity("scope", "task", "task", "attempt", "run", "reconciliation")
	with pytest.raises(InvalidTaskError, match="RunOptions"):
		AgentTaskExecutor(lambda name: None, lambda value: None)._options(identity)
	with pytest.raises(ValueError, match="identity"):
		AgentTaskExecutor(lambda name: None, lambda value: RunOptions(run_id="other"))._options(identity)
	with pytest.raises(TaskError, match="Agent not registered"):
		await AgentTaskExecutor(lambda name: None).require_agent("missing")


async def test_reconciliation_requires_binding_and_trusted_approval_state(service):
	with pytest.raises(CorrectableTaskError, match="current task"):
		reconciliation_binding()
	binding, lease = await setup_tree(service)
	effect = await block_child(service, lease)
	await observe(binding)
	args = (await proposal(service, effect)).model_dump(mode="json")
	with bind_task(binding), pytest.raises(TypeError, match="trusted tool approval"):
		await reconcile(args, {"approval": {"status": "approved"}})


@pytest.mark.parametrize("cleanup_error", [False, True])
async def test_root_timeout_preserves_cleanup_failure_and_durable_error(service, cleanup_error):
	record = await blocked_root(service, ExecutionPolicy(execution_timeout_seconds=1))
	closed = asyncio.Event()

	async def execute(binding):
		try:
			await asyncio.Event().wait()
		finally:
			closed.set()
			if cleanup_error:
				raise ValueError("timeout cleanup failed")

	runner = RootReconciler(service, "reconciler", execute)
	with pytest.raises(ValueError if cleanup_error else ExecutionTimeoutError):
		await runner.run(record)
	assert closed.is_set()
	stored = await service.get("task")
	assert stored.reconciliation_runs[-1].error == (
		"timeout cleanup failed" if cleanup_error else "Task task reconciliation timed out"
	)
	assert not runner._runs
	await runner.close()


async def test_root_deadline_rejects_callback_that_returns_after_cancellation(service):
	record = await blocked_root(service, ExecutionPolicy(execution_timeout_seconds=1))

	async def execute(binding):
		try:
			await asyncio.Event().wait()
		except asyncio.CancelledError:
			return

	runner = RootReconciler(service, "reconciler", execute)
	with pytest.raises(ExecutionTimeoutError, match="reconciliation timed out"):
		await runner.run(record)
	stored = await service.get("task")
	assert stored.status == "blocked" and stored.reconciliation_runs[-1].status == "no_conclusion"
	assert stored.reconciliation_runs[-1].error == "Task task reconciliation timed out"
	assert not runner._runs

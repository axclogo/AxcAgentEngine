"""Runtime failures remain explicit across scheduling and verification. 调度与验收中的运行失败保持显式。"""

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

from axc_agent_engine.extensions.errors import MissingServiceError
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution import AgentTaskExecutor
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution_scope import task_execution_scope
from axc_agent_engine.plugins.runtime.task_runtime.domain.runtime import TaskRuntime
from axc_agent_engine.plugins.runtime.task_runtime.errors import InvalidTaskError, TaskError
from axc_agent_engine.plugins.runtime.task_runtime.models import ExecutionPolicy, SettlementStatus, WorkspaceSpec
from axc_agent_engine.plugins.runtime.task_runtime.verification import VerifierRegistry
from tests.task_fixtures import contract, submitted_event
from tests.tasks.test_runtime import resources, response, verify_count
from tests.tasks.test_store_service import candidate


def executor():
	async def stream(*args, **kwargs):
		yield await submitted_event(response())

	return AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream))


async def test_resources_and_runtime_lifetime_are_explicit(service):
	base = resources(service.store)
	for overrides in ({"store": None}, {"max_concurrent": True}, {"max_concurrent": 0}):
		with pytest.raises(ValueError):
			TaskRuntime(replace(base, **overrides), executor())
	runtime = TaskRuntime(base, executor())
	with pytest.raises(MissingServiceError, match="workspaces"):
		await runtime.submit_task(
			contract(workspace=WorkspaceSpec(base_revision="a" * 40, allowed_paths=("src",))), "root"
		)
	for value in (0, -1, 86401):
		with pytest.raises(ValueError):
			await runtime.wait_task("missing", timeout_seconds=value)
	with pytest.raises(ValueError):
		await runtime.run_workers(poll_interval_seconds=0)
	await runtime.close()
	with pytest.raises(RuntimeError, match="closed"):
		await runtime.submit_task(contract(), "root")


async def test_wait_exposes_unknown_or_failed_dependencies_without_spinning(service):
	runtime = TaskRuntime(resources(service.store), executor())
	await runtime.submit_task(contract("upstream"), "upstream")
	lease = await service.claim("upstream", "worker", 1)
	await service.settle(lease, "lost acknowledgement", SettlementStatus.UNKNOWN)
	await runtime.submit_task(contract(dependencies=("upstream",)), "root")
	assert (await asyncio.wait_for(runtime.wait_task("task"), 1)).reason == "dependencies_pending"
	assert (await runtime.wait_task("upstream")).status == "blocked"
	with task_execution_scope("task"), pytest.raises(TaskError, match="descendants"):
		await runtime.wait_task("upstream")
	await runtime.close()


async def test_missing_or_invalid_verifier_never_fakes_acceptance(service):
	registry = VerifierRegistry()
	with pytest.raises(TaskError, match="not registered"):
		registry.get_verifier("missing")

	async def invalid(request):
		return {"passed": True}

	registry.register_verifier(
		"test_verifier",
		invalid,
		description="Verify the fixture contract independently",
		rule_schema={"type": "object", "additionalProperties": False},
	)
	with pytest.raises(ValueError, match="unique"):
		registry.register_verifier(
			"test_verifier",
			invalid,
			description="Verify the fixture contract independently",
			rule_schema={"type": "object", "additionalProperties": False},
		)
	runtime = TaskRuntime(replace(resources(service.store), verifiers=registry), executor())
	await runtime.submit_task(contract(), "root")
	with pytest.raises(InvalidTaskError, match="VerificationRecord"):
		await runtime.execute_task("task")
	assert (await runtime.get_task("task")).status == "blocked"
	await runtime.close()


async def test_verification_evidence_must_exist_and_be_content_verified(service):
	from axc_agent_engine.plugins.runtime.task_runtime.domain.artifacts import artifact_reference
	from axc_agent_engine.plugins.runtime.task_runtime.domain.ownership import lease_for

	base = resources(service.store)
	registry = VerifierRegistry()

	async def verify(request):
		ref = artifact_reference(lease_for(request.record), b"actual check evidence", "text/plain")
		await base.artifacts.put(ref, b"actual check evidence")
		return (await verify_count(request)).model_copy(update={"evidence": (ref,)})

	registry.register_verifier(
		"test_verifier",
		verify,
		description="Verify the fixture contract independently",
		rule_schema={"type": "object", "additionalProperties": False},
	)
	runtime = TaskRuntime(replace(base, verifiers=registry), executor())
	await runtime.submit_task(contract(), "root")
	record = await runtime.execute_task("task")
	assert record.status == "accepted"
	assert await base.artifacts.read(record.attempts[-1].verifications[0].evidence[0]) == b"actual check evidence"
	await runtime.close()


async def test_heartbeat_does_not_turn_concurrent_completion_into_failure(service, monkeypatch):
	runtime = TaskRuntime(resources(service.store), executor())
	await service.submit(contract(policy=ExecutionPolicy(lease_seconds=1)), "root")
	lease = await service.claim("task", "worker", 1)
	await candidate(service, lease)
	record = await service.begin_verification(lease)
	renewed = asyncio.Event()
	original = runtime.service.renew

	async def race(current):
		request = SimpleNamespace(
			record=record, check=record.contract.checks[0], requirements=record.attempts[-1].manifest.requirements
		)
		await service.finish_verification(lease, (await verify_count(request),))
		renewed.set()
		return await original(current)

	monkeypatch.setattr(runtime.service, "renew", race)
	monitor = asyncio.create_task(runtime._monitor(lease))
	await asyncio.wait_for(renewed.wait(), 2)
	await asyncio.sleep(0.02)
	assert not monitor.done()
	assert (await service.get("task")).status == "accepted"
	monitor.cancel()
	with pytest.raises(asyncio.CancelledError):
		await monitor
	await runtime.close()


async def test_competing_claim_returns_actual_owner_without_duplicate_execution(service, monkeypatch):
	runtime = TaskRuntime(resources(service.store), executor())
	await runtime.submit_task(contract(), "root")
	original = runtime.service.claim

	async def competing(task_id, worker_id, version):
		await service.claim(task_id, "competing-worker", version)
		return await original(task_id, worker_id, version)

	monkeypatch.setattr(runtime.service, "claim", competing)
	actual = await runtime.execute_task("task")
	assert actual.status == "running"
	assert len(actual.attempts) == 1
	assert actual.attempts[-1].worker_id == "competing-worker"
	await runtime.close()


async def test_heartbeat_reports_external_cancellation_and_fences_expired_owner(service):
	from axc_agent_engine.extensions.errors import ExecutionCancelledError

	runtime = TaskRuntime(resources(service.store), executor())
	await service.submit(contract(policy=ExecutionPolicy(lease_seconds=1)), "root")
	lease = await service.claim("task", "worker", 1)
	await service.cancel("task", 2, "external stop")
	with pytest.raises(ExecutionCancelledError):
		await asyncio.wait_for(runtime._monitor(lease), 2)
	await runtime.close()

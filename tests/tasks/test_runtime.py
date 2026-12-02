"""End-to-end task execution without model-network dependencies. 无模型网络依赖的端到端任务执行。"""

import asyncio
import json
from types import SimpleNamespace

import pytest

from axc_agent_engine.adapters.storage.task_artifacts import InMemoryTaskArtifactStore
from axc_agent_engine.extensions.events import Event
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.plugins.runtime.task_runtime.contracts import TASKS
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution import AgentTaskExecutor
from axc_agent_engine.plugins.runtime.task_runtime.domain.runtime import TaskRuntime
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskExecutionError
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	EffectResolution,
	ExecutionPolicy,
	RequirementRevision,
	TaskStatus,
	VerificationRecord,
)
from axc_agent_engine.plugins.runtime.task_runtime.plugin import task_runtime_plugin
from axc_agent_engine.plugins.runtime.task_runtime.resources import TaskResources
from axc_agent_engine.plugins.runtime.task_runtime.verification import VerifierRegistry, result_hash
from tests.engine.test_engine_task_lifecycle import SequenceLLMProvider, _write_agent_yaml
from tests.host import host_engine
from tests.task_fixtures import candidate_response, contract, submitted_event


async def verify_count(request):
	result = request.record.attempts[-1].result
	assert request.requirements[0].source_text == "计数必须为正整数。"
	return VerificationRecord(
		check_id=request.check.check_id,
		verifier_id=request.check.verifier_id,
		contract_hash=request.record.contract.digest,
		result_hash=result_hash(result),
		passed=result.output == {"count": 1},
		detail="直接检查结构化输出是否为预期计数",
	)


def resources(store):
	verifiers = VerifierRegistry()
	verifiers.register_verifier(
		"test_verifier",
		verify_count,
		description="Verify the fixture contract independently",
		rule_schema={"type": "object", "additionalProperties": False},
	)
	return TaskResources("project", store, InMemoryTaskArtifactStore(), verifiers)


def response(count=1):
	return json.dumps({"output": {"count": count}, "completed_requirements": ["R1"]})


async def test_engine_executes_registered_agent_and_independent_verifier(store, tmp_path):
	engine = host_engine(runtime_plugins=(task_runtime_plugin(resources(store)),))
	model = SequenceLLMProvider([candidate_response(response())])
	path = _write_agent_yaml(str(tmp_path), "worker")
	await engine.load_agent_template(path).instantiate(models=AgentModels(default=model))
	await engine.capabilities.require(TASKS).requirements.create(
		RequirementRevision(
			scope_id="project",
			requirement_id="R1",
			revision=1,
			source_text="计数必须为正整数。",
		)
	)
	await engine.capabilities.require(TASKS).submit_task(contract(), "key")
	result = await engine.capabilities.require(TASKS).execute_task("task")
	assert result.status == TaskStatus.ACCEPTED
	assert result.attempts[-1].result.output == {"count": 1}
	assert result.attempts[-1].manifest.requirements[0].source_text == "计数必须为正整数。"
	assert "计数必须为正整数。" in model.calls[0][-1]["content"]
	await engine.close()


async def test_schema_valid_wrong_business_result_is_rejected(service):
	async def stream(*args, **kwargs):
		yield await submitted_event(response(2))

	agent = SimpleNamespace(name="worker", stream_run=stream)
	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: agent))
	await runtime.submit_task(contract(), "key")
	result = await runtime.execute_task("task")
	assert result.status == TaskStatus.FAILED
	assert result.attempts[-1].verifications[0].passed is False
	await runtime.close()


async def test_caller_timeout_does_not_claim_cancellation(service):
	entered, release = asyncio.Event(), asyncio.Event()
	effects = []

	async def stream(*args, **kwargs):
		entered.set()
		await release.wait()
		effects.append("effect")
		yield await submitted_event(response())

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)))
	await runtime.submit_task(contract(), "key")
	caller = asyncio.create_task(runtime.execute_task("task"))
	await entered.wait()
	caller.cancel()
	with pytest.raises(asyncio.CancelledError):
		await caller
	assert (await runtime.get_task("task")).status == TaskStatus.RUNNING
	release.set()
	assert (await runtime.execute_task("task")).status == TaskStatus.ACCEPTED
	assert effects == ["effect"]
	await runtime.close()


async def test_explicit_cancel_stops_worker_and_preserves_unknown_effects(service):
	entered, closed = asyncio.Event(), asyncio.Event()
	effects = []

	async def stream(*args, **kwargs):
		try:
			entered.set()
			await asyncio.Event().wait()
			effects.append("should never happen")
			yield await submitted_event(response())
		finally:
			closed.set()

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)))
	await runtime.submit_task(contract(), "key")
	caller = asyncio.create_task(runtime.execute_task("task"))
	await entered.wait()
	record = await runtime.get_task("task")
	await runtime.cancel_task("task", expected_version=record.state_version, reason="stop")
	await caller
	await closed.wait()
	assert effects == []
	assert (await runtime.get_task("task")).status == TaskStatus.BLOCKED
	await runtime.close()


async def test_cancelled_agent_is_not_an_empty_success(service):
	async def stream(*args, **kwargs):
		yield Event.cancelled("stop")

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)))
	await runtime.submit_task(contract(), "key")
	record = await runtime.execute_task("task")
	assert record.status == TaskStatus.BLOCKED
	assert record.cancellation_requested is True
	assert record.attempts[-1].result is None
	await runtime.close()


def test_engine_does_not_create_implicit_task_resources():
	with pytest.raises(LookupError, match="tasks.runtime"):
		_ = host_engine().capabilities.require(TASKS)


async def test_rejected_attempt_can_execute_again_without_cached_result(service):
	responses = iter([response(2), response(1)])

	async def stream(*args, **kwargs):
		yield await submitted_event(next(responses))

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)))
	await runtime.submit_task(contract().model_copy(update={"policy": ExecutionPolicy(max_attempts=2)}), "key")
	assert (await runtime.execute_task("task")).status == TaskStatus.READY
	accepted = await runtime.execute_task("task")
	assert accepted.status == TaskStatus.ACCEPTED
	assert len(accepted.attempts) == 2
	assert accepted.attempts[0].attempt_id != accepted.attempts[1].attempt_id
	await runtime.close()


async def test_nested_same_agent_executes_with_single_capacity(service):
	from dataclasses import replace

	from axc_agent_engine.plugin_support.concurrency import ExecutionLimiter

	engine_limit = ExecutionLimiter(1)
	agent_limit = ExecutionLimiter(1)

	async def stream(*args, **kwargs):
		async with engine_limit.slot(), agent_limit.slot():
			task_id = kwargs["options"].metadata["task_id"]
			if task_id != "grandchild":
				child_id = "child" if task_id == "task" else "grandchild"
				parent = await runtime.get_task(task_id)
				child = contract(child_id).model_copy(
					update={
						"parent_task_id": task_id,
						"parent_attempt_id": parent.attempts[-1].attempt_id,
					}
				)
				await runtime.submit_task(child, child_id)
				assert (await runtime.execute_task(child_id)).status == TaskStatus.ACCEPTED
			yield await submitted_event(response())

	runtime = TaskRuntime(
		replace(resources(service.store), max_concurrent=1),
		AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)),
	)
	await runtime.submit_task(contract(), "key")
	assert (await asyncio.wait_for(runtime.execute_task("task"), timeout=5)).status == TaskStatus.ACCEPTED
	await runtime.close()


async def test_structured_terminal_artifacts_are_preserved_and_bound_into_dependency_context(service):
	from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import current_binding

	prompts = []

	async def stream(prompt, **kwargs):
		prompts.append(prompt)
		binding = current_binding()
		ref = await runtime.publish_artifact(binding.lease, "原始产物".encode(), "text/plain")
		candidate = {
			"output": {"count": 1},
			"completed_requirements": ["R1"],
			"artifacts": [ref.model_dump(mode="json")],
		}
		yield await submitted_event(candidate)

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)))
	await runtime.submit_task(contract(), "producer")
	producer = await runtime.execute_task("task")
	ref = producer.attempts[-1].result.artifacts[0]
	assert await runtime.resources.artifacts.read(ref) == "原始产物".encode()
	await runtime.submit_task(
		contract("consumer").model_copy(update={"dependencies": ("task",), "inputs": (ref,)}), "consumer"
	)
	consumer = await runtime.execute_task("consumer")
	assert consumer.status == TaskStatus.ACCEPTED
	assert consumer.attempts[-1].manifest.input_artifacts == (ref,)
	assert len(consumer.attempts[-1].manifest.dependency_contexts) == 1
	assert ref.artifact_id in prompts[-1]
	await runtime.close()


async def test_required_context_overflow_is_a_known_failure_before_agent_runs(service):
	from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError

	async def stream(*args, **kwargs):
		raise AssertionError("must not run")
		yield await submitted_event(response())

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)))
	await runtime.submit_task(
		contract().model_copy(update={"policy": ExecutionPolicy(required_input_bytes=1)}), "overflow"
	)
	with pytest.raises(TaskError, match="input budget"):
		await runtime.execute_task("task")
	record = await runtime.get_task("task")
	assert record.status == TaskStatus.FAILED
	assert record.attempts[-1].settlement == "known"
	await runtime.close()


async def test_execution_deadline_stops_worker_and_requires_effect_reconciliation(service):
	closed = asyncio.Event()

	async def stream(*args, **kwargs):
		try:
			await asyncio.Event().wait()
			yield await submitted_event(response())
		finally:
			closed.set()

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)))
	await runtime.submit_task(
		contract().model_copy(update={"policy": ExecutionPolicy(execution_timeout_seconds=1)}), "deadline"
	)
	result = await asyncio.wait_for(runtime.execute_task("task"), 3)
	assert result.status == TaskStatus.BLOCKED
	assert closed.is_set()
	assert result.cancellation_requested
	assert len(await runtime.get_task_events("task")) >= 4
	resolved = await runtime.reconcile_effects(
		"task", expected_version=result.state_version, resolution=EffectResolution.STOP_WITH_KNOWN_EFFECTS
	)
	assert resolved.status == TaskStatus.CANCELLED
	await runtime.close()


@pytest.mark.parametrize("terminal", ["missing", "error"])
async def test_agent_terminal_protocol_failures_are_not_accepted(service, terminal):
	from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError

	async def stream(*args, **kwargs):
		if terminal == "error":
			yield Event.error("model failed")

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)))
	await runtime.submit_task(contract(), "terminal")
	with pytest.raises((TaskExecutionError, TaskError)):
		await runtime.execute_task("task")
	assert (await runtime.get_task("task")).status == TaskStatus.BLOCKED
	await runtime.close()


async def test_failed_dependency_keeps_consumer_blocked_and_original_error(service):

	calls = []

	async def stream(*args, **kwargs):
		calls.append(kwargs["options"].metadata["task_id"])
		yield Event.error("dependency execution failed")

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)))
	await runtime.submit_task(contract("dependency"), "dependency")
	await runtime.submit_task(contract("consumer", dependencies=("dependency",)), "consumer")
	try:
		consumer = await runtime.execute_task("consumer")
		assert consumer.status == TaskStatus.BLOCKED
		assert consumer.reason == "dependencies_pending"
		assert consumer.attempts == ()
		dependency = await runtime.get_task("dependency")
		assert dependency.attempts[-1].error == "dependency execution failed"
		assert calls == ["dependency"]
	finally:
		await runtime.close()

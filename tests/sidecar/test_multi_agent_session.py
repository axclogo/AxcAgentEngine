"""Session turns share the task kernel and cannot hide rejection. 会话轮次共用任务内核且不能隐藏验收拒绝。"""

import json
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from axc_agent_engine.host import InMemoryTaskArtifactStore, TaskSubmission
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution import AgentTaskExecutor
from axc_agent_engine.plugins.runtime.task_runtime.domain.runtime import TaskRuntime
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError
from axc_agent_engine.plugins.runtime.task_runtime.models import VerificationRecord
from axc_agent_engine.plugins.runtime.task_runtime.resources import TaskResources
from axc_agent_engine.plugins.runtime.task_runtime.verification import VerifierRegistry, result_hash
from axc_agent_engine.sidecar.multi_agent import (
	MultiAgentEvent,
	MultiAgentEventType,
	MultiAgentSession,
	SessionConfig,
	SessionMode,
	SessionTurn,
)
from axc_agent_engine.sidecar.multi_agent.session import MultiAgentEventSink
from tests.task_fixtures import contract, submitted_event


def session_resources(service, replies):
	def get_agent(name):
		async def stream(*args, **kwargs):
			yield await submitted_event(json.dumps({"output": replies[name], "completed_requirements": ["R1"]}))

		return SimpleNamespace(name=name, stream_run=stream)

	async def verify(request):
		result = request.record.attempts[-1].result
		return VerificationRecord(
			check_id=request.check.check_id,
			verifier_id=request.check.verifier_id,
			contract_hash=request.record.contract.digest,
			result_hash=result_hash(result),
			passed=result.output != "rejected",
			detail="Host checks the delivered turn",
		)

	verifiers = VerifierRegistry()
	verifiers.register_verifier(
		"test_verifier",
		verify,
		description="Verify the fixture contract independently",
		rule_schema={"type": "object", "additionalProperties": False},
	)
	runtime = TaskRuntime(
		TaskResources("project", service.store, InMemoryTaskArtifactStore(), verifiers), AgentTaskExecutor(get_agent)
	)

	def factory(turn: SessionTurn):
		task_id = f"{turn.session_id}-{turn.index}"
		return TaskSubmission(
			contract=contract(task_id).model_copy(
				update={
					"agent_name": turn.agent_name,
					"objective": turn.prompt,
					"output_schema": {"type": "string"},
				}
			),
			idempotency_key=task_id,
		)

	return runtime, factory


def test_event_sink_copies_done_metadata():
	metadata = {"stats": {"total_speaks": 1}}
	event: MultiAgentEvent = MultiAgentEventSink().done("done", 1, metadata)
	metadata["stats"]["total_speaks"] = 2
	assert event.metadata == {"stats": {"total_speaks": 1}}


async def test_session_only_presents_accepted_turns_and_original_requirements(service):
	runtime, factory = session_resources(service, {"alpha": "first", "beta": "second"})
	session = MultiAgentSession(
		[SimpleNamespace(name="alpha"), SimpleNamespace(name="beta")],
		runtime,
		factory,
		SessionConfig(topic="topic", max_rounds=1),
	)
	events = [event async for event in session.stream()]
	assert [event.content for event in events if event.type == MultiAgentEventType.MESSAGE] == ["first", "second"]
	assert events[-1].metadata["total_speaks"] == 2
	records = await runtime.service.list_tasks()
	assert len(records) == 2
	assert all(record.status == "accepted" for record in records)
	assert all(record.attempts[-1].manifest.requirements[0].source_text == "计数必须为正整数。" for record in records)
	await runtime.close()


async def test_session_rejection_cannot_become_done(service):
	runtime, factory = session_resources(service, {"alpha": "rejected"})
	session = MultiAgentSession([SimpleNamespace(name="alpha")], runtime, factory, SessionConfig(max_rounds=1))
	events = []
	with pytest.raises(TaskError, match="failed"):
		async for event in session.stream():
			events.append(event)
	assert not any(event.type == MultiAgentEventType.DONE for event in events)
	assert (await runtime.service.list_tasks())[0].status == "failed"
	await runtime.close()


async def test_social_feed_and_persona_are_presentation_over_accepted_results(service):
	runtime, factory = session_resources(
		service, {"alpha": '{"type":"post","content":"json"}', "beta": '{"type":"post","content":"plain"}'}
	)
	session = MultiAgentSession(
		[SimpleNamespace(name="alpha"), SimpleNamespace(name="beta")],
		runtime,
		factory,
		SessionConfig(mode=SessionMode.SOCIAL, topic="topic", max_rounds=1, persona={"alpha": {"role": "analyst"}}),
	)
	assert "analyst" in session._build_prompt(SimpleNamespace(name="alpha"))
	await session.run()
	feed = session._shared.artifacts["feed"]
	assert feed[0]["content"] == "json"
	assert feed[1]["content"] == "plain"
	await runtime.close()


async def test_manual_stop_does_not_create_tasks(service):
	runtime, factory = session_resources(service, {"alpha": "first"})
	session = MultiAgentSession([SimpleNamespace(name="alpha")], runtime, factory)
	session.stop()
	events = [event async for event in session.stream()]
	assert events[-1].content == "手动停止"
	assert await runtime.service.list_tasks() == []
	await runtime.close()


async def test_manual_stop_between_speakers_does_not_dispatch_next_turn(service):
	runtime, factory = session_resources(service, {"alpha": "first", "beta": "second"})
	session = MultiAgentSession([SimpleNamespace(name="alpha"), SimpleNamespace(name="beta")], runtime, factory)
	events = []
	async for event in session.stream():
		events.append(event)
		if event.type == MultiAgentEventType.MESSAGE:
			session.stop()
	assert events[-1].content == "手动停止"
	assert len(await runtime.service.list_tasks()) == 1
	await runtime.close()


async def test_manual_stop_skips_semantic_evaluation_at_next_round(service):
	runtime, factory = session_resources(service, {"alpha": "first"})
	check = AsyncMock(side_effect=[(False, ""), TimeoutError("stop model unavailable")])
	session = MultiAgentSession(
		[SimpleNamespace(name="alpha")],
		runtime,
		factory,
		SessionConfig(stop_condition=SimpleNamespace(should_stop=check)),
	)
	events = []
	async for event in session.stream():
		events.append(event)
		if event.type == MultiAgentEventType.ROUND_END:
			session.stop()
	assert events[-1].type == MultiAgentEventType.DONE
	assert events[-1].content == "手动停止"
	check.assert_awaited_once()
	assert len(await runtime.service.list_tasks()) == 1
	await runtime.close()


async def test_debate_example_injects_model_for_semantic_stop(service, monkeypatch):
	example = import_module("examples.07_simulation.run_debate")
	runtime, factory = session_resources(service, {"pro": "argument", "con": "counterargument"})
	utility = SimpleNamespace(ask=AsyncMock(return_value="YES"), close=AsyncMock())

	def template(path):
		name = "pro" if path.endswith("agent_pro.yaml") else "con"
		return SimpleNamespace(instantiate=AsyncMock(return_value=SimpleNamespace(name=name)))

	engine = SimpleNamespace(tasks=runtime, load_agent_template=template, close=runtime.close)
	monkeypatch.setattr(example, "discussion_host", AsyncMock(return_value=(engine, factory)))
	monkeypatch.setattr(example, "_agent_models", lambda: SimpleNamespace(default=utility, close=AsyncMock()))
	await example.main()
	utility.ask.assert_awaited_once()
	assert all(record.status == "accepted" for record in await runtime.service.list_tasks())

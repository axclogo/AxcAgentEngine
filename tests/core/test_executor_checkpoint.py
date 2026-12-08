"""Tests for Executor checkpoint persistence."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from axc_agent_engine.adapters.storage.checkpoints import InMemoryCheckpointStore
from axc_agent_engine.extensions import PluginContext
from axc_agent_engine.extensions.agent import AgentDefinition, AgentResources
from axc_agent_engine.extensions.events import Event, EventType
from axc_agent_engine.extensions.execution import ExecutionConfig, ExecutionContext, ExecutionServices
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.run_request import RunOptions
from axc_agent_engine.extensions.schema import LLMMessage, LLMResponse
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.host import Checkpoint, CheckpointStatus, LLMUsage
from axc_agent_engine.plugins.general.observability.tracing.plugin import TracingPlugin
from axc_agent_engine.plugins.runtime.agent_runtime.executor import Executor
from axc_agent_engine.plugins.runtime.agent_runtime.plugin_manager import PluginManager
from axc_agent_engine.plugins.runtime.model_runtime.caller import LLMCaller
from axc_agent_engine.plugins.runtime.tool_runtime.tools.registry import ToolRegistry
from axc_agent_engine.plugins.runtime.workflow_runtime.workflow.state import resume_snapshot_from_checkpoint
from tests.host import fixture_strategy, host_agent, host_executor
from tests.tooling import declared_tool


def _provider(responses: list[dict]):
	provider = MagicMock(model="checkpoint-model", tool_name_mapping=None)
	call_count = [0]

	async def chat(messages, tools=None, **kwargs):
		idx = min(call_count[0], len(responses) - 1)
		call_count[0] += 1
		resp = responses[idx]
		return LLMResponse(
			message=LLMMessage(
				role=resp.get("role", "assistant"),
				content=resp.get("content", "") or "",
				tool_calls=resp.get("tool_calls", []),
			),
			usage=LLMUsage(input_tokens=1, output_tokens=1),
		)

	provider.chat = chat
	provider.stream = None
	return provider


async def _collect(executor: Executor) -> list:
	events = []
	async for event in executor.run_stream("hi"):
		events.append(event)
	return events


def _recording_provider(responses: list[dict], captured_messages: list[list[dict]]):
	provider = MagicMock(model="checkpoint-model", tool_name_mapping=None)
	call_count = [0]

	async def chat(messages, tools=None, **kwargs):
		captured_messages.append(list(messages))
		idx = min(call_count[0], len(responses) - 1)
		call_count[0] += 1
		resp = responses[idx]
		return LLMResponse(
			message=LLMMessage(
				role=resp.get("role", "assistant"),
				content=resp.get("content", "") or "",
				tool_calls=resp.get("tool_calls", []),
			),
			usage=LLMUsage(input_tokens=1, output_tokens=1),
		)

	provider.chat = chat
	provider.stream = None
	return provider


async def test_executor_writes_start_round_and_done_checkpoints():
	store = InMemoryCheckpointStore()
	pm = PluginManager([])
	caller = LLMCaller(_provider([{"content": "done"}]), None, pm)
	ctx = ExecutionContext(
		config=ExecutionConfig(stream=False),
		services=ExecutionServices(checkpoint_store=store),
	)
	ctx.state.metadata["run_id"] = "run-simple"
	executor = host_executor(caller, ToolRegistry(), pm, ctx)

	events = await _collect(executor)

	assert events[-1].type == EventType.DONE
	checkpoints = await store.list_checkpoints("run-simple")
	assert [item.kind for item in checkpoints] == ["execution", "round", "execution"]
	assert checkpoints[0].status == CheckpointStatus.RUNNING
	assert checkpoints[-1].status == CheckpointStatus.COMPLETED
	assert checkpoints[-1].state["result"] == "done"
	assert checkpoints[-1].state["metadata"]["run_id"] == "run-simple"


async def test_executor_raises_when_checkpoint_store_save_fails():
	class BrokenCheckpointStore(InMemoryCheckpointStore):
		async def save_checkpoint(self, checkpoint):
			raise RuntimeError("checkpoint write failed")

	store = BrokenCheckpointStore()
	pm = PluginManager([])
	caller = LLMCaller(_provider([{"content": "done"}]), None, pm)
	ctx = ExecutionContext(
		config=ExecutionConfig(stream=False),
		services=ExecutionServices(checkpoint_store=store),
	)
	ctx.state.metadata["run_id"] = "run-broken"
	executor = host_executor(caller, ToolRegistry(), pm, ctx)

	with pytest.raises(ExceptionGroup) as caught:
		await _collect(executor)
	assert len(caught.value.exceptions) == 2
	assert all(isinstance(error, RuntimeError) for error in caught.value.exceptions)
	assert all(str(error) == "checkpoint write failed" for error in caught.value.exceptions)


async def test_executor_writes_round_completed_checkpoint_after_tool_call():
	tool_call_msg = {
		"role": "assistant",
		"content": "",
		"tool_calls": [{"id": "tc-1", "function": {"name": "echo", "arguments": json.dumps({"msg": "hi"})}}],
	}
	store = InMemoryCheckpointStore()
	pm = PluginManager([])
	caller = LLMCaller(_provider([tool_call_msg, {"content": "final"}]), None, pm)
	registry = ToolRegistry()

	async def echo(args, ctx):
		return ToolOutput.text(args["msg"])

	registry.register(
		declared_tool(
			name="echo",
			execute=echo,
			parameters={"type": "object", "properties": {"msg": {"type": "string"}}, "required": ["msg"]},
			display_name="测试工具",
		)
	)
	ctx = ExecutionContext(
		config=ExecutionConfig(stream=False, max_rounds=5),
		services=ExecutionServices(checkpoint_store=store),
	)
	ctx.state.metadata["run_id"] = "run-tool"
	executor = host_executor(caller, registry, pm, ctx)

	events = await _collect(executor)

	assert events[-1].type == EventType.DONE
	checkpoints = await store.list_checkpoints("run-tool")
	round_completed = [
		item for item in checkpoints if item.kind == "round" and item.status == CheckpointStatus.COMPLETED
	]
	assert len(round_completed) == 1
	assert round_completed[0].state["tool_calls"] == ["echo"]
	assert any(msg.get("role") == "tool" for msg in round_completed[0].state["messages"])


async def test_executor_writes_failed_checkpoint_on_error_event():
	store = InMemoryCheckpointStore()
	pm = PluginManager([])
	caller = LLMCaller(_provider([{"content": ""}]), None, pm)
	ctx = ExecutionContext(
		config=ExecutionConfig(stream=False, max_rounds=0),
		services=ExecutionServices(checkpoint_store=store),
	)
	ctx.state.metadata["run_id"] = "run-error"
	executor = host_executor(caller, ToolRegistry(), pm, ctx)

	events = await _collect(executor)

	assert events[-1].type == EventType.ERROR
	checkpoints = await store.list_checkpoints("run-error")
	assert checkpoints[-1].status == CheckpointStatus.FAILED
	assert "Exceeded max rounds" in checkpoints[-1].state["error"]


async def test_error_event_marks_trace_root_failed():
	spans = []
	tracing = TracingPlugin()
	tracing.initialize({"enabled": True, "output": "callback"}, PluginContext())
	tracing.set_callback(spans.append)
	pm = PluginManager([tracing])
	caller = LLMCaller(_provider([{"content": ""}]), None, pm)
	ctx = ExecutionContext(config=ExecutionConfig(stream=False, max_rounds=0))
	ctx.state.metadata["run_id"] = "run-error"
	executor = host_executor(caller, ToolRegistry(), pm, ctx)

	events = await _collect(executor)

	root = next(span for span in spans if span["type"] == "execution")
	assert events[-1].type == EventType.ERROR
	assert root["success"] is False
	assert root["error"]["message"] == events[-1].content


def test_executor_restores_checkpoint_state():
	pm = PluginManager([])
	caller = LLMCaller(_provider([{"content": "unused"}]), None, pm)
	ctx = ExecutionContext(config=ExecutionConfig(stream=False))
	executor = host_executor(caller, ToolRegistry(), pm, ctx)
	checkpoint = Checkpoint(
		run_id="resume-run",
		sequence=2,
		state={
			"system_prompt": "",
			"strategy": "por",
			"state_version": 1,
			"cursor": {"current_round": 2},
			"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}],
			"usage": {"input_tokens": 11, "output_tokens": 7},
			"metadata": {},
		},
	)

	executor.load_resume_snapshot(checkpoint.run_id, resume_snapshot_from_checkpoint(checkpoint))

	assert ctx.state.metadata["run_id"] == "resume-run"
	assert ctx.state.current_round == 2
	assert ctx.state.total_input_tokens == 11
	assert ctx.state.total_output_tokens == 7
	assert executor.message_store.get_all() == checkpoint.state["messages"]


async def test_executor_continues_from_restored_checkpoint_without_reinitializing_messages():
	captured_messages: list[list[dict]] = []
	store = InMemoryCheckpointStore()
	pm = PluginManager([])
	caller = LLMCaller(_recording_provider([{"content": "resumed"}], captured_messages), None, pm)
	ctx = ExecutionContext(
		config=ExecutionConfig(stream=False, max_rounds=5),
		services=ExecutionServices(checkpoint_store=store),
	)
	executor = host_executor(caller, ToolRegistry(), pm, ctx)
	messages = [
		{"role": "system", "content": "system"},
		{"role": "user", "content": "original"},
		{"role": "assistant", "content": "partial"},
	]
	checkpoint = Checkpoint(
		run_id="resume-run-stream",
		sequence=3,
		state={
			"system_prompt": "",
			"strategy": "por",
			"state_version": 1,
			"cursor": {"current_round": 2},
			"messages": messages,
			"usage": {"input_tokens": 11, "output_tokens": 7},
			"metadata": {"session_id": "session-a", "agent_name": "agent-a"},
		},
	)
	executor.load_resume_snapshot(checkpoint.run_id, resume_snapshot_from_checkpoint(checkpoint))

	events = []
	async for event in executor.run_stream("new user input should not be appended during resume"):
		events.append(event)

	assert events[-1].type == EventType.DONE
	assert captured_messages[0] == messages
	assert ctx.state.current_round == 3
	assert ctx.state.metadata["session_id"] == "session-a"
	assert ctx.state.metadata["agent_name"] == "agent-a"
	checkpoints = await store.list_checkpoints("resume-run-stream")
	assert checkpoints[0].state["cursor"]["current_round"] == 2
	assert "current_round" not in checkpoints[0].state
	assert checkpoints[-1].status == CheckpointStatus.COMPLETED


def _executor_for_branch_tests(routing_mode: str = "auto", system_prompt: str = ""):
	pm = PluginManager([])
	caller = LLMCaller(_provider([{"content": "react"}]), None, pm)
	ctx = ExecutionContext(config=ExecutionConfig(stream=False, max_rounds=5, system_prompt=system_prompt))
	return host_executor(caller, ToolRegistry(), pm, ctx, strategy=fixture_strategy(routing_mode)), ctx


async def test_executor_restores_por_checkpoint_and_runs_resume_branch(monkeypatch):
	executor, ctx = _executor_for_branch_tests()
	seen = {}

	class Runner:
		async def run_from_checkpoint_state(self, checkpoint_state, user_message, run_id):
			seen.update({"checkpoint": checkpoint_state, "user_message": user_message, "run_id": run_id})
			yield Event.done("resumed por")

	monkeypatch.setattr(executor._loop, "_new_por_runner", lambda: Runner())
	executor.load_resume_snapshot(
		"por-run", {"system_prompt": "", "state_version": 1, "strategy": "por", "strategy_state": {"step": 2}}
	)

	events = [event async for event in executor.run_stream("continue")]

	assert events[-1].type == EventType.DONE
	assert events[-1].content == "resumed por"
	assert seen == {"checkpoint": {"step": 2}, "user_message": "continue", "run_id": "por-run"}
	assert "por_resume_checkpoint" not in ctx.state.metadata


async def test_executor_por_first_generates_and_runs_plan(monkeypatch):
	executor, _ctx = _executor_for_branch_tests(routing_mode="por_first")
	plan = MagicMock()
	plan.steps = [object()]
	seen = {}

	async def generate_plan(llm, ctx, user_message):
		seen["generated_for"] = user_message
		return plan

	class Runner:
		async def run(self, received_plan, user_message):
			seen["plan"] = received_plan
			seen["run_message"] = user_message
			yield Event.done("por done")

	monkeypatch.setattr(
		"axc_agent_engine.plugins.general.reasoning.por.plugin.PlanningService.generate_plan", generate_plan
	)
	monkeypatch.setattr(executor._loop, "_new_por_runner", lambda: Runner())

	events = [event async for event in executor.run_stream("make plan")]

	assert events[-1].content == "por done"
	assert seen["generated_for"] == "make plan"
	assert seen["plan"] is plan


async def test_executor_por_first_plan_error(monkeypatch):
	executor, _ctx = _executor_for_branch_tests(routing_mode="por_first")

	async def failing_plan(llm, ctx, user_message):
		raise RuntimeError("planner down")

	monkeypatch.setattr(
		"axc_agent_engine.plugins.general.reasoning.por.plugin.PlanningService.generate_plan", failing_plan
	)
	error_events = [event async for event in executor.run_stream("bad")]
	assert error_events[-1].type == EventType.ERROR
	assert error_events[-1].content == "planner down"


async def test_por_handoff_only_accepts_a_valid_plan():
	executor, _ctx = _executor_for_branch_tests()
	for content in ("plain text", '{"goal":"g","steps":[]}'):
		assert executor._loop._handoff({"content": content}, "goal") is None
	from axc_agent_engine.extensions.errors import SchemaError

	with pytest.raises(SchemaError):
		executor._loop._handoff({"content": '{"goal":"g","steps":[{"step_id":1,"depends_on":[2]}]}'}, "goal")


async def test_executor_exception_path_writes_failed_checkpoint_and_lifecycle_error(monkeypatch):
	store = InMemoryCheckpointStore()
	executor, _ctx = _executor_for_branch_tests()
	executor._ctx.services.checkpoint_store = store
	executor._ctx.state.metadata["run_id"] = "exception-run"

	async def broken_loop(user_message, state):
		raise RuntimeError("loop exploded")
		yield

	monkeypatch.setattr(executor._loop, "run", broken_loop)

	with pytest.raises(RuntimeError, match="loop exploded"):
		[event async for event in executor.run_stream("boom")]

	checkpoints = await store.list_checkpoints("exception-run")
	assert checkpoints[-1].status == CheckpointStatus.FAILED
	assert checkpoints[-1].state["phase"] == "exception"


def test_executor_init_messages_can_skip_user_message():
	executor, _ctx = _executor_for_branch_tests(system_prompt="system")
	executor.skip_user_init = True

	executor._init_messages("user")

	assert [msg["role"] for msg in executor.message_store.get_all()] == ["system"]


async def test_agent_resume_stream_restores_latest_execution_checkpoint():
	from axc_agent_engine.adapters.storage.in_memory import InMemoryMessagePersistence
	from axc_agent_engine.extensions.schema import RuntimeConfig
	from axc_agent_engine.plugins.runtime.session_runtime.manager import SessionManager

	captured_messages: list[list[dict]] = []
	store = InMemoryCheckpointStore()
	messages = [
		{"role": "system", "content": "system"},
		{"role": "user", "content": "original"},
		{"role": "assistant", "content": "partial"},
	]
	await store.save_checkpoint(
		Checkpoint(
			run_id="agent-resume",
			sequence=2,
			kind="round",
			status=CheckpointStatus.INTERRUPTED,
			state={
				"system_prompt": "",
				"strategy": "por",
				"state_version": 1,
				"cursor": {"current_round": 2},
				"messages": messages,
				"usage": {"input_tokens": 0, "output_tokens": 0},
				"metadata": {"session_id": "s1", "agent_name": "agent"},
			},
		)
	)
	persistence = InMemoryMessagePersistence()
	session_manager = SessionManager("agent", persistence=persistence)
	agent = host_agent(
		plugins=[],
		definition=AgentDefinition(
			name="agent", description="", system_prompt="system", runtime=RuntimeConfig(max_rounds=5)
		),
		models=AgentModels(default=_recording_provider([{"content": "resumed"}], captured_messages), fallback=None),
		resources=AgentResources(session_manager=session_manager, services=ExecutionServices(checkpoint_store=store)),
	)

	events = []
	async for event in agent.stream_resume_run("agent-resume", options=RunOptions(stream=False)):
		events.append(event)

	assert events[-1].type == EventType.DONE
	assert events[-1].content == "resumed"
	assert captured_messages[0] == messages
	session = await agent.get_session("s1")
	assert session is not None
	assert session.messages[-1]["content"] == "resumed"
	persisted = await persistence.load(session_manager._scope_id, "s1")
	assert persisted[-1]["content"] == "resumed"

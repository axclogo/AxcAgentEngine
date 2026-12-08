"""Host operations and events share persisted boundaries. 宿主操作和事件共用持久化边界。"""

import asyncio
from pathlib import Path
from typing import Any

import pytest
import yaml

from axc_agent_engine.adapters.storage.in_memory import InMemoryKVStore
from axc_agent_engine.extensions.errors import (
	MissingServiceError,
	NotFoundError,
	StateConflictError,
)
from axc_agent_engine.extensions.events import EventType
from axc_agent_engine.extensions.host import HostServices
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.schema import LLMStreamChunk
from axc_agent_engine.plugins.general.context.compress.plugin import CompressPlugin
from axc_agent_engine.plugins.general.reasoning.react.plugin import ReActPlugin
from axc_agent_engine.plugins.runtime.agent_runtime.host import Host
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
from tests.host import host_engine
from tests.models import TextProvider


async def make_engine(tmp_path: Path, model: Any, config: dict | None) -> tuple[Host, Any]:
	async def stream(*args: Any, **kwargs: Any) -> Any:
		reply = await model.chat(*args, **kwargs)
		yield LLMStreamChunk(content_delta=reply.message.content, finish_reason="stop")

	model.stream = stream
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, CompressPlugin])
	engine = host_engine(plugin_registry=registry, services=HostServices(kv_store=InMemoryKVStore()))
	path = tmp_path / "agent.yaml"
	plugins = {"react": {"enabled": True}}
	if config is not None:
		plugins["compress"] = {"enabled": True, **config}
	path.write_text(yaml.safe_dump({"name": "a", "plugins": plugins}))
	agent = await engine.load_agent_template(str(path)).instantiate(
		models=AgentModels(default=model, utility=TextProvider(model.ask))
	)
	return engine, agent


async def test_rolling_summary_events_and_manual_boundary(tmp_path: Path, mock_llm: Any) -> None:
	mock_llm.ask.side_effect = ["first", "second", "manual"]
	engine, agent = await make_engine(tmp_path, mock_llm, {"summary": {"after_rounds": 2}})
	try:
		assert await agent.find_compaction_state("s") is None
		for index in range(5):
			events = [event async for event in agent.stream_run(f"message-{index}", session_id="s")]
			compacted = [e for e in events if e.type == EventType.CONTEXT_COMPACTED]
			assert len(compacted) == int(index in (1, 3))
			if compacted:
				meta = compacted[0].metadata
				assert meta["agent_name"] == "a" and meta["session_id"] == "s" and meta["trigger"] == "auto"
				assert meta["rounds_covered"] == index + 1 and meta["created_at"] > 0
				assert meta["tokens_before"] > 0 and meta["tokens_after"] > 0
		prompt = mock_llm.ask.call_args_list[1].args[0]
		assert "first" in prompt and "message-2" in prompt and "message-0" not in prompt
		before = await agent.get_compaction_state("s")
		assert (before.summary, before.rounds_covered, before.round_count) == ("second", 4, 5)
		state = await agent.compact_session("s")
		assert (state.summary, state.rounds_covered, state.round_count) == ("manual", 5, 5)
		assert state == await agent.get_compaction_state("s")
		assert "second" in mock_llm.ask.call_args.args[0] and "message-4" in mock_llm.ask.call_args.args[0]
		queued = [engine.events.get_nowait() for _ in range(engine.events.qsize())]
		assert [e.metadata["trigger"] for e in queued] == ["auto", "auto", "manual"]
		with pytest.raises(StateConflictError, match="没有可压缩"):
			await agent.compact_session("s")
	finally:
		await engine.close()


@pytest.mark.parametrize(
	"config,message",
	[
		(None, "exactly one loaded compression plugin"),
		({"summary": {"enabled": False}}, "摘要已关闭"),
		({}, "没有可压缩"),
		({"boundary": {"enabled": False}}, "持久化已关闭"),
	],
)
async def test_manual_rejects_unavailable_operation(
	tmp_path: Path, mock_llm: Any, config: dict | None, message: str
) -> None:
	engine, agent = await make_engine(tmp_path, mock_llm, config)
	try:
		with pytest.raises(MissingServiceError if config is None else StateConflictError, match=message):
			await agent.compact_session("s")
		if config is None:
			with pytest.raises(MissingServiceError if config is None else StateConflictError, match=message):
				await agent.get_compaction_state("s")
	finally:
		await engine.close()


async def test_manual_rejects_running_session_without_waiting(tmp_path: Path, mock_llm: Any) -> None:
	entered, release = asyncio.Event(), asyncio.Event()
	reply = mock_llm.chat.return_value

	async def chat(*args: Any, **kwargs: Any) -> Any:
		entered.set()
		await release.wait()
		return reply

	mock_llm.chat.side_effect = chat
	engine, agent = await make_engine(tmp_path, mock_llm, {})
	run = asyncio.create_task(agent.run("input", session_id="s"))
	try:
		await asyncio.wait_for(entered.wait(), 1)
		with pytest.raises(RuntimeError, match="Session is busy"):
			await asyncio.wait_for(agent.compact_session("s"), 0.1)
	finally:
		release.set()
		await run
		await engine.close()


async def test_failure_event_and_unchanged_persisted_summary(tmp_path: Path, mock_llm: Any) -> None:
	engine, agent = await make_engine(tmp_path, mock_llm, {"summary": {"after_rounds": 2}})
	try:
		await agent.run("one", session_id="s")
		await agent.compact_session("s")
		await agent.run("two", session_id="s")
		previous = await agent.get_compaction_state("s")
		mock_llm.ask.side_effect = RuntimeError("provider unavailable")
		with pytest.raises(RuntimeError, match="provider unavailable"):
			await agent.compact_session("s")
		assert await agent.get_compaction_state("s") == previous
		failed = engine.events.get_nowait()
		assert failed.type == EventType.CONTEXT_COMPACTED
		failed = engine.events.get_nowait()
		assert failed.type == EventType.CONTEXT_COMPACTION_FAILED
		assert failed.metadata == {
			"agent_name": "a",
			"session_id": "s",
			"trigger": "manual",
			"error": "provider unavailable",
		}
		events = []
		with pytest.raises(RuntimeError, match="provider unavailable"):
			async for event in agent.stream_run("three", session_id="s"):
				events.append(event)
		assert events[-1].type == EventType.CONTEXT_COMPACTION_FAILED
		assert events[-1].metadata["trigger"] == "auto"
	finally:
		await engine.close()


async def test_host_operation_contract_and_identity_errors(
	tmp_path: Path, mock_llm: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
	from unittest.mock import AsyncMock

	engine, agent = await make_engine(tmp_path, mock_llm, {})
	try:
		registry = PluginRegistry()
		registry.register_plugin(CompressPlugin)
		assert registry.get_plugin_declaration("compress").host_operations
		assert engine.resources is not None
		with pytest.raises(NotFoundError, match="Agent is not loaded"):
			engine.get_agent("missing")
		with pytest.raises(ValueError, match="nonempty"):
			await agent.compact_session("")
		monkeypatch.setattr(agent, "_call_host_operation", AsyncMock(return_value={"summary": "fake"}))
		with pytest.raises(StateConflictError, match="invalid state"):
			await agent.get_compaction_state("s")
		monkeypatch.setattr(agent, "_call_host_operation", AsyncMock(return_value=None))
		with pytest.raises(RuntimeError, match="no boundary"):
			await agent.compact_session("s")
	finally:
		await engine.close()


async def test_manual_compaction_excludes_same_session_only(tmp_path: Path, mock_llm: Any) -> None:
	entered, release = asyncio.Event(), asyncio.Event()

	async def summarize(prompt: str) -> str:
		entered.set()
		await release.wait()
		return "manual summary"

	engine, agent = await make_engine(tmp_path, mock_llm, {})
	await agent.run("history", session_id="s")
	mock_llm.ask.side_effect = summarize
	operation = asyncio.create_task(agent.compact_session("s"))
	try:
		await asyncio.wait_for(entered.wait(), 1)
		with pytest.raises(RuntimeError, match="Session is busy"):
			await agent.compact_session("s")
		assert await asyncio.wait_for(agent.run("parallel", session_id="other"), 1) == "hello"
		with pytest.raises(ValueError, match="nonempty"):
			async with agent._session_gate.exclusive(""):
				pytest.fail("empty scope admitted")
	finally:
		release.set()
		await operation
		await engine.close()


async def test_compaction_survives_reloading_agent(tmp_path: Path, mock_llm: Any) -> None:
	engine, agent = await make_engine(tmp_path, mock_llm, {"summary": {"after_rounds": 2}})
	try:
		await agent.run("old one", session_id="s")
		await agent.run("old two", session_id="s")
		await agent.run("new one", session_id="s")
		before = await agent.get_compaction_state("s")
		await engine.unload_agent("a")
		agent = await engine.load_agent_template(str(tmp_path / "agent.yaml")).instantiate(
			models=AgentModels(default=mock_llm, utility=TextProvider(mock_llm.ask))
		)
		assert await agent.get_compaction_state("s") == before
		state = await agent.compact_session("s")
		assert state.rounds_covered == state.round_count == 3
		assert "test response" in mock_llm.ask.call_args.args[0] and "new one" in mock_llm.ask.call_args.args[0]
	finally:
		await engine.close()


@pytest.mark.parametrize("failure", ["empty", "storage"])
async def test_summary_or_storage_failure_preserves_boundary(
	tmp_path: Path, mock_llm: Any, failure: str, monkeypatch: pytest.MonkeyPatch
) -> None:
	from unittest.mock import AsyncMock

	engine, agent = await make_engine(tmp_path, mock_llm, {})
	try:
		await agent.run("initial", session_id="s")
		await agent.compact_session("s")
		await agent.run("pending", session_id="s")
		before = await agent.get_compaction_state("s")
		if failure == "empty":
			mock_llm.ask.return_value = " "
			error, message = ValueError, "empty summary"
		else:
			plugin = next(p for p in agent._plugin_manager.plugins if p.name == "compress")
			monkeypatch.setattr(plugin._boundary_store, "save", AsyncMock(side_effect=OSError("disk failure")))
			error, message = OSError, "disk failure"
		with pytest.raises(error, match=message):
			await agent.compact_session("s")
		assert await agent.get_compaction_state("s") == before
		last = [engine.events.get_nowait() for _ in range(engine.events.qsize())][-1]
		assert last.type == EventType.CONTEXT_COMPACTION_FAILED
	finally:
		await engine.close()

"""Known write outcomes remain resumable and forkable. 已确定的写工具结果仍可恢复与分叉。"""

import asyncio

import pytest

from axc_agent_engine.adapters.storage.checkpoints import InMemoryCheckpointStore
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.errors import (
	HostActionRequiredError,
	StateConflictError,
)
from axc_agent_engine.extensions.events import EventType
from axc_agent_engine.extensions.run_request import RunOptions
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput
from tests.engine.test_session_rewind import ScriptedProvider, _response, collect, host
from tests.manifests import behavior_manifest


class WriteProbe(BasePlugin):
	category = "capability"
	manifest = behavior_manifest("write_probe")
	config_schema = config_schema([])


def _write_tool(outcome: str, calls: list[str]) -> ToolDefinition:
	async def write(args, context):
		calls.append(context["tool_call_id"])
		if outcome == "exception":
			raise RuntimeError("write outcome unknown")
		if outcome == "timeout":
			await asyncio.Event().wait()
		return ToolOutput.error("Agent 不存在") if outcome == "error" else ToolOutput.text("written")

	declaration = ToolDeclaration(
		"write_probe",
		"测试工具",
		"Write probe",
		description="Write a probe value.",
		parameters={"type": "object", "properties": {}},
		invocation="agent",
		availability=None,
	)
	return ToolDefinition.from_declaration(declaration, ToolExecution(execute=write, is_read_only=False, timeout=0.02))


@pytest.mark.parametrize("outcome", ["success", "error", "exception", "timeout"])
async def test_write_outcome_controls_resume_and_fork(tmp_path, monkeypatch, outcome):
	calls: list[str] = []
	tool = _write_tool(outcome, calls)
	monkeypatch.setattr(WriteProbe, "tool_declarations", (tool.declaration,))
	monkeypatch.setattr(WriteProbe, "get_tools", lambda self: [tool])
	call = {"id": "write-1", "type": "function", "function": {"name": "write_probe", "arguments": "{}"}}
	provider = ScriptedProvider([_response(tool_calls=[call]), _response("done"), _response("continued")])
	store = InMemoryCheckpointStore()
	async with host(tmp_path, provider, None, store, WriteProbe) as (_, agent):
		events = await collect(agent.stream_run("write", session_id="s", options=RunOptions(run_id="r")))
		if outcome == "exception":
			assert any(event.type == EventType.ERROR and "write outcome unknown" in event.content for event in events)
			assert not any(event.type == EventType.DONE for event in events)
		else:
			assert events[-1].type == EventType.DONE
		assert calls == ["write-1"]
		cut = await store.find_latest_checkpoint("r")
		assert cut is not None
		if outcome in {"exception", "timeout"}:
			assert "write-1" in cut.state["unsettled_writes"]
			assert not cut.forkable
			with pytest.raises(HostActionRequiredError, match="Tool outcome requires reconciliation before resume"):
				await collect(agent.stream_resume_run("r"))
			with pytest.raises(StateConflictError, match="unsettled writes"):
				await agent.fork_run("r", cut.id)
			return
		completed = [cp for cp in await store.list_checkpoints("r") if cp.state.get("phase") in {"round_end", "done"}]
		assert completed and all(not cp.state.get("unsettled_writes") for cp in completed)
		assert cut.forkable
		if outcome == "error":
			assert any(msg["role"] == "tool" and "Agent 不存在" in msg["content"] for msg in cut.state["messages"])
		assert (await collect(agent.stream_resume_run("r", "continue")))[-1].content == "continued"
		branch = await agent.fork_run("r", cut.id)
		assert (await collect(agent.stream_resume_run(branch.run_id)))[-1].content == "done"
		assert calls == ["write-1"]

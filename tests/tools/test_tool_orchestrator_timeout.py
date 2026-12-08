"""Tests for orchestration-level tool call timeout boundaries."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from axc_agent_engine.adapters.storage.audit import InMemoryAuditSink
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.execution import ExecutionConfig, ExecutionContext, ExecutionServices
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.host import AuditEventType
from axc_agent_engine.plugins.runtime.tool_runtime.tools.registry import ToolRegistry
from tests.manifests import behavior_manifest
from tests.tool_host import host_tool_calls as execute_tool_calls
from tests.tooling import declared_tool


@pytest.mark.parametrize("phase", [AuditEventType.TOOL_CALL_STARTED, AuditEventType.TOOL_CALL_COMPLETED])
async def test_audit_timeout_is_not_reported_as_retryable_tool_timeout(phase):
	error = TimeoutError("audit storage timed out")
	events = []

	async def record(event):
		events.append(event.type)
		if event.type == phase:
			raise error

	execute = AsyncMock(return_value=ToolOutput.text("written"))
	registry = ToolRegistry()
	registry.register(declared_tool(name="write", execute=execute, is_read_only=False, display_name="写入"))
	ctx = ExecutionContext(
		config=ExecutionConfig(step_timeout=10),
		services=ExecutionServices(audit_sink=SimpleNamespace(record=record)),
	)
	settled = []
	ctx.runtime.after_write = settled.append
	with pytest.raises(TimeoutError, match="audit storage timed out") as caught:
		await execute_tool_calls([{"name": "write", "arguments": {}, "id": "write-1"}], registry, [], ctx)
	assert caught.value is error
	assert AuditEventType.TOOL_CALL_FAILED not in events
	assert execute.await_count == (phase == AuditEventType.TOOL_CALL_COMPLETED)
	assert settled == (["write-1"] if phase == AuditEventType.TOOL_CALL_COMPLETED else [])


class HangingPostHookPlugin(BasePlugin):
	category = "capability"
	manifest = behavior_manifest("hanging_post_hook")

	async def post_tool_call(self, exec_ctx, tool_name, arguments, result, duration_ms):
		await asyncio.sleep(10)
		return result


async def test_nested_hook_tool_call_preserves_outer_runtime_identity():
	registry = ToolRegistry()
	for name in ("outer", "inner"):
		registry.register(
			declared_tool(name=name, execute=AsyncMock(return_value=ToolOutput.text("ok")), display_name=name)
		)

	class NestedHook(BasePlugin):
		category = "capability"
		manifest = behavior_manifest("nestedhook")

		async def post_tool_call(self, ctx, tool_name, arguments, result, duration_ms):
			if tool_name == "outer":
				await execute_tool_calls([{"name": "inner", "arguments": {}, "id": "inner-1"}], registry, [], ctx)
				current = ctx.runtime.plugin_states["_tool_runtime_contexts"][id(asyncio.current_task())]
				assert current["tool_call_id"] == "outer-1"
			return result

	ctx = ExecutionContext(config=ExecutionConfig(step_timeout=10))
	results = await execute_tool_calls(
		[{"name": "outer", "arguments": {}, "id": "outer-1"}], registry, [NestedHook()], ctx
	)
	assert results[0].success
	assert ctx.runtime.plugin_states["_tool_runtime_contexts"] == {}


@pytest.mark.parametrize("is_error", [False, True])
async def test_returned_write_is_settled_before_post_hook_timeout(is_error):
	async def write(args, ctx):
		return ToolOutput.error("rejected") if is_error else ToolOutput.text("written")

	registry = ToolRegistry()
	registry.register(declared_tool(name="write", execute=write, is_read_only=False, display_name="测试工具"))
	ctx = ExecutionContext(config=ExecutionConfig(step_timeout=0.02))
	settled = []
	ctx.runtime.after_write = settled.append
	results = await execute_tool_calls(
		[{"name": "write", "arguments": {}, "id": "write-1"}], registry, [HangingPostHookPlugin()], ctx
	)
	assert not results[0].success
	assert "timeout" in results[0].error.lower()
	assert settled == ["write-1"]


async def test_step_timeout_bounds_entire_tool_orchestration():
	async def fast_tool(args, ctx):
		return ToolOutput.text("ok")

	registry = ToolRegistry()
	registry.register(declared_tool(name="fast", execute=fast_tool, timeout=10, display_name="测试工具"))
	audit = InMemoryAuditSink()
	ctx = ExecutionContext(
		config=ExecutionConfig(step_timeout=0.02),
		services=ExecutionServices(audit_sink=audit),
	)

	results = await execute_tool_calls(
		[{"name": "fast", "arguments": {}, "id": "call-1"}],
		registry,
		[HangingPostHookPlugin()],
		ctx,
	)

	assert len(results) == 1
	assert not results[0].success
	assert "timeout" in results[0].error.lower()

	events = await audit.list_events()
	assert [event.type for event in events] == [
		AuditEventType.TOOL_CALL_STARTED,
		AuditEventType.TOOL_CALL_FAILED,
	]
	assert events[-1].error["code"] == "tool.call_timeout"
	assert events[-1].error["category"] == "timeout"
	assert events[-1].error["retryable"] is True


async def test_task_wait_requested_timeout_extends_step_timeout():
	async def wait_task(args, ctx):
		await asyncio.sleep(0.04)
		return ToolOutput.text("ok")

	registry = ToolRegistry()
	registry.register(
		declared_tool(
			name="wait_task",
			execute=wait_task,
			timeout=0,
			capability="agent_call",
			display_name="测试工具",
			orchestration_timeout=lambda args: args["timeout_seconds"] + 1,
		)
	)
	ctx = ExecutionContext(config=ExecutionConfig(step_timeout=0.02, allowed_capabilities=frozenset({"agent_call"})))

	results = await execute_tool_calls(
		[{"name": "wait_task", "arguments": {"task_id": "child", "timeout_seconds": 0.1}, "id": "call-1"}],
		registry,
		[],
		ctx,
	)

	assert results[0].success is True
	assert results[0].context_view() == "ok"

"""Tests for plugin post_tool_call with ToolOutput."""

import pytest

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.execution import ExecutionConfig, ExecutionContext, ExecutionState
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.runtime.agent_runtime.plugin_manager import PluginManager
from axc_agent_engine.plugins.runtime.tool_runtime.tools.registry import ToolRegistry
from tests.manifests import behavior_manifest
from tests.tool_host import host_tool_calls as execute_tool_calls
from tests.tooling import declared_tool


class TestPluginPostToolCallToolOutput:
	@pytest.mark.asyncio
	async def test_plugin_receives_tooloutput(self):
		"""Plugin post_tool_call receives ToolOutput, not str."""
		received = {}

		class CapturePlugin(BasePlugin):
			category = "capability"
			manifest = behavior_manifest("capture")

			async def post_tool_call(self, exec_ctx, tool_name, arguments, result, duration_ms):
				received["result_type"] = type(result).__name__
				received["content"] = result.content if hasattr(result, "content") else None
				return result

		async def my_tool(args, ctx):
			return ToolOutput.text("hello from tool")

		reg = ToolRegistry()
		reg.register(
			declared_tool(
				name="t", execute=my_tool, parameters={"type": "object", "properties": {}}, display_name="测试工具"
			)
		)
		ctx = ExecutionContext(config=ExecutionConfig(), state=ExecutionState())
		pm = PluginManager([CapturePlugin()])
		results = await execute_tool_calls([{"name": "t", "arguments": {}, "id": "x"}], reg, pm.plugins, ctx)
		assert results[0].success
		assert received["result_type"] == "ToolOutput"
		assert received["content"] == "hello from tool"

	@pytest.mark.asyncio
	async def test_plugin_can_modify_tooloutput(self):
		"""Plugin can modify ToolOutput content."""

		class ModifyPlugin(BasePlugin):
			category = "capability"
			manifest = behavior_manifest("modify")

			async def post_tool_call(self, exec_ctx, tool_name, arguments, result, duration_ms):
				result.summary = "modified by plugin"
				return result

		async def my_tool(args, ctx):
			return ToolOutput.text("original")

		reg = ToolRegistry()
		reg.register(
			declared_tool(
				name="t", execute=my_tool, parameters={"type": "object", "properties": {}}, display_name="测试工具"
			)
		)
		ctx = ExecutionContext(config=ExecutionConfig(), state=ExecutionState())
		pm = PluginManager([ModifyPlugin()])
		results = await execute_tool_calls([{"name": "t", "arguments": {}, "id": "x"}], reg, pm.plugins, ctx)
		assert results[0].success
		assert results[0].output.summary == "modified by plugin"

	@pytest.mark.asyncio
	async def test_multiple_plugins_chain(self):
		"""Multiple plugins chain post_tool_call correctly."""

		class Plugin1(BasePlugin):
			category = "capability"
			manifest = behavior_manifest("p1")
			priority = 10

			async def post_tool_call(self, exec_ctx, tool_name, arguments, result, duration_ms):
				result.metadata["p1"] = True
				return result

		class Plugin2(BasePlugin):
			category = "capability"
			manifest = behavior_manifest("p2")
			priority = 20

			async def post_tool_call(self, exec_ctx, tool_name, arguments, result, duration_ms):
				result.metadata["p2"] = True
				return result

		async def my_tool(args, ctx):
			return ToolOutput.text("data")

		reg = ToolRegistry()
		reg.register(
			declared_tool(
				name="t", execute=my_tool, parameters={"type": "object", "properties": {}}, display_name="测试工具"
			)
		)
		ctx = ExecutionContext(config=ExecutionConfig(), state=ExecutionState())
		pm = PluginManager([Plugin1(), Plugin2()])
		results = await execute_tool_calls([{"name": "t", "arguments": {}, "id": "x"}], reg, pm.plugins, ctx)
		assert results[0].output.metadata.get("p1") is True
		assert results[0].output.metadata.get("p2") is True

	@pytest.mark.asyncio
	async def test_plugin_error_raises(self):
		"""Plugin post_tool_call errors propagate."""

		class BadPlugin(BasePlugin):
			category = "capability"
			manifest = behavior_manifest("bad")

			async def post_tool_call(self, exec_ctx, tool_name, arguments, result, duration_ms):
				raise RuntimeError("plugin crash")

		async def my_tool(args, ctx):
			return ToolOutput.text("ok")

		reg = ToolRegistry()
		reg.register(
			declared_tool(
				name="t", execute=my_tool, parameters={"type": "object", "properties": {}}, display_name="测试工具"
			)
		)
		ctx = ExecutionContext(config=ExecutionConfig(), state=ExecutionState())
		pm = PluginManager([BadPlugin()])
		with pytest.raises(RuntimeError, match="plugin crash"):
			await execute_tool_calls([{"name": "t", "arguments": {}, "id": "x"}], reg, pm.plugins, ctx)

	@pytest.mark.asyncio
	async def test_plugin_error_raises_without_extra_flag(self):
		"""Plugin hook errors propagate without opt-in flags."""

		class StrictPlugin(BasePlugin):
			category = "capability"
			manifest = behavior_manifest("strict")

			async def post_tool_call(self, exec_ctx, tool_name, arguments, result, duration_ms):
				raise RuntimeError("strict failure")

		async def my_tool(args, ctx):
			return ToolOutput.text("ok")

		reg = ToolRegistry()
		reg.register(
			declared_tool(
				name="t", execute=my_tool, parameters={"type": "object", "properties": {}}, display_name="测试工具"
			)
		)
		ctx = ExecutionContext(config=ExecutionConfig(), state=ExecutionState())
		pm = PluginManager([StrictPlugin()])
		with pytest.raises(RuntimeError, match="strict failure"):
			await execute_tool_calls([{"name": "t", "arguments": {}, "id": "x"}], reg, pm.plugins, ctx)

	@pytest.mark.asyncio
	async def test_post_hook_not_called_on_failure(self):
		"""post_tool_call is NOT called when tool execution fails."""
		called = {"count": 0}

		class CountPlugin(BasePlugin):
			category = "capability"
			manifest = behavior_manifest("count")

			async def post_tool_call(self, exec_ctx, tool_name, arguments, result, duration_ms):
				called["count"] += 1
				return result

		async def failing_tool(args, ctx):
			raise ValueError("tool error")

		reg = ToolRegistry()
		reg.register(
			declared_tool(
				name="t", execute=failing_tool, parameters={"type": "object", "properties": {}}, display_name="测试工具"
			)
		)
		ctx = ExecutionContext(config=ExecutionConfig(), state=ExecutionState())
		pm = PluginManager([CountPlugin()])
		with pytest.raises(ValueError, match="tool error"):
			await execute_tool_calls([{"name": "t", "arguments": {}, "id": "x"}], reg, pm.plugins, ctx)
		assert called["count"] == 0


class TestRepetitionGuardWithToolOutput:
	@pytest.mark.asyncio
	async def test_tracks_context_view(self):
		from axc_agent_engine.plugins.general.governance.repetition_guard.plugin import RepetitionGuardPlugin

		p = RepetitionGuardPlugin()
		p.initialize({"rules": [{"type": "result_pattern", "pattern": "same result", "limit": 2}]}, None)
		ctx = ExecutionContext()
		output = ToolOutput.text("same result")
		await p.post_tool_call(ctx, "tool", {}, output, 10)
		assert not p.should_stop(ctx)[0]
		await p.post_tool_call(ctx, "tool", {}, output, 10)
		assert p.should_stop(ctx)[0]


class TestTracingWithToolOutput:
	@pytest.mark.asyncio
	async def test_tracing_records_success(self):
		from axc_agent_engine.extensions import PluginContext
		from axc_agent_engine.plugins.general.observability.tracing.plugin import TracingPlugin

		spans_captured = []
		plugin_ctx = PluginContext()
		p = TracingPlugin()
		p.initialize({"output": "callback", "include_result": True}, plugin_ctx)
		p.set_callback(lambda span: spans_captured.append(span))
		reg = ToolRegistry()

		async def test_tool(args, ctx):
			return ToolOutput.text("tool result")

		reg.register(declared_tool(name="test_tool", execute=test_tool, is_read_only=True, display_name="测试工具"))
		ctx = ExecutionContext()
		await p.on_execution_start(ctx)
		await execute_tool_calls(
			[{"name": "test_tool", "arguments": {"arg": "val"}, "id": "test-call"}],
			reg,
			[p],
			ctx,
		)
		tool_spans = [s for s in spans_captured if s.get("type") == "tool_call"]
		assert len(tool_spans) == 1
		assert tool_spans[0]["success"] is True


class TestHooksWithToolOutput:
	@pytest.mark.asyncio
	async def test_hooks_log_action(self):
		from axc_agent_engine.plugins.general.integration.hooks.plugin import HooksPlugin

		p = HooksPlugin()
		p.initialize({"rules": [{"event": "post_tool_call", "action": "log"}]}, None)
		ctx = ExecutionContext()
		output = ToolOutput.text("result data")
		result = await p.post_tool_call(ctx, "my_tool", {}, output, 100)
		# Should return output unchanged
		assert result is output

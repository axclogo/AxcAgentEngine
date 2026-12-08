"""Tests for capability-based tool permission gating."""

import pytest

from axc_agent_engine.extensions.execution import ExecutionConfig, ExecutionContext, ExecutionState
from axc_agent_engine.extensions.schema import Capability
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.runtime.agent_runtime.plugin_manager import PluginManager
from axc_agent_engine.plugins.runtime.tool_runtime.tools.registry import ToolRegistry
from tests.tool_host import host_tool_calls as execute_tool_calls
from tests.tooling import declared_tool


class TestCapabilityGate:
	@pytest.mark.asyncio
	async def test_tool_rejected_when_capability_not_allowed(self):
		"""Tool with capability not in allowed_capabilities is rejected."""

		async def fake_shell(args, ctx):
			return ToolOutput.text("should not run")

		reg = ToolRegistry()
		reg.register(
			declared_tool(name="shell", execute=fake_shell, capability=Capability.SHELL, display_name="测试工具")
		)
		ctx = ExecutionContext(
			config=ExecutionConfig(allowed_capabilities=frozenset({Capability.FILE_READ})),
			state=ExecutionState(),
		)
		pm = PluginManager([])
		results = await execute_tool_calls(
			[{"name": "shell", "arguments": {"command": "ls"}, "id": "tc-1"}], reg, pm.plugins, ctx
		)
		assert not results[0].success
		assert "not allowed" in results[0].error

	@pytest.mark.asyncio
	async def test_tool_allowed_when_capability_in_set(self):
		"""Tool with capability in allowed_capabilities executes normally."""

		async def fake_read(args, ctx):
			return ToolOutput.text("file content")

		reg = ToolRegistry()
		reg.register(
			declared_tool(
				name="file_read",
				execute=fake_read,
				capability=Capability.FILE_READ,
				is_read_only=True,
				display_name="测试工具",
			)
		)
		ctx = ExecutionContext(
			config=ExecutionConfig(allowed_capabilities=frozenset({Capability.FILE_READ})),
			state=ExecutionState(),
		)
		pm = PluginManager([])
		results = await execute_tool_calls(
			[{"name": "file_read", "arguments": {"path": "test.py"}, "id": "tc-1"}], reg, pm.plugins, ctx
		)
		assert results[0].success

	@pytest.mark.asyncio
	async def test_tool_rejected_when_no_capabilities_configured(self):
		"""Tools with capabilities require explicit allowed_capabilities."""

		async def fake_shell(args, ctx):
			return ToolOutput.text("should not run")

		reg = ToolRegistry()
		reg.register(
			declared_tool(name="shell", execute=fake_shell, capability=Capability.SHELL, display_name="测试工具")
		)
		ctx = ExecutionContext(config=ExecutionConfig(), state=ExecutionState())
		pm = PluginManager([])
		results = await execute_tool_calls(
			[{"name": "shell", "arguments": {"command": "ls"}, "id": "tc-1"}], reg, pm.plugins, ctx
		)
		assert not results[0].success
		assert "not allowed" in results[0].error

	@pytest.mark.asyncio
	async def test_tool_without_capability_always_allowed(self):
		"""Tools without capability field are always allowed regardless of config."""

		async def fake_tool(args, ctx):
			return ToolOutput.text("ok")

		reg = ToolRegistry()
		reg.register(declared_tool(name="custom", execute=fake_tool, display_name="测试工具"))
		ctx = ExecutionContext(
			config=ExecutionConfig(allowed_capabilities=frozenset({Capability.FILE_READ})),
			state=ExecutionState(),
		)
		pm = PluginManager([])
		results = await execute_tool_calls([{"name": "custom", "arguments": {}, "id": "tc-1"}], reg, pm.plugins, ctx)
		assert results[0].success

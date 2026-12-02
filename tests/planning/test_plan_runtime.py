"""Tests for PlanRuntime and PORRunner."""

from unittest.mock import MagicMock

from axc_agent_engine.bundles.default import create_runtime_kernel
from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.plugins.general.reasoning.por.planning.por_runner import PORRunner
from axc_agent_engine.plugins.general.reasoning.por.planning.runtime import PlanRuntime
from axc_agent_engine.plugins.runtime.agent_runtime.plugin_manager import PluginManager
from axc_agent_engine.plugins.runtime.session_runtime.messages import MessageStore
from axc_agent_engine.plugins.runtime.tool_runtime.tools.registry import ToolRegistry


class TestPlanRuntime:
	def test_dataclass_fields(self):
		llm = MagicMock()
		ms = MessageStore()
		reg = ToolRegistry()
		pm = PluginManager([])
		ctx = ExecutionContext()
		ctx.services.capabilities = create_runtime_kernel().scope
		rt = PlanRuntime(llm_caller=llm, message_store=ms, registry=reg, plugin_manager=pm, ctx=ctx)
		assert rt.llm_caller is llm
		assert rt.message_store is ms
		assert rt.registry is reg
		assert rt.plugin_manager is pm
		assert rt.ctx is ctx

	def test_por_runner_with_runtime(self):
		llm = MagicMock()
		ms = MessageStore()
		reg = ToolRegistry()
		pm = PluginManager([])
		ctx = ExecutionContext()
		ctx.services.capabilities = create_runtime_kernel().scope
		rt = PlanRuntime(llm_caller=llm, message_store=ms, registry=reg, plugin_manager=pm, ctx=ctx)
		runner = PORRunner(runtime=rt)
		assert runner is not None

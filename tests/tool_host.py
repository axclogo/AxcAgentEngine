"""Explicit hook composition for tool integration tests. 工具集成测试显式装配钩子。"""

from axc_agent_engine.bundles.default import create_runtime_kernel
from axc_agent_engine.plugins.runtime.agent_runtime.plugin_manager import PluginManager
from axc_agent_engine.plugins.runtime.tool_runtime.tools.orchestrator import execute_tool_calls


async def host_tool_calls(tool_calls, registry, plugins, ctx):
	hooks = PluginManager(plugins) if isinstance(plugins, list) else plugins
	if ctx.services.capabilities is not None:
		return await execute_tool_calls(tool_calls, registry, hooks, ctx)
	kernel = create_runtime_kernel()
	ctx.services.capabilities = kernel.scope
	try:
		return await execute_tool_calls(tool_calls, registry, hooks, ctx)
	finally:
		ctx.services.capabilities = None
		await kernel.close()

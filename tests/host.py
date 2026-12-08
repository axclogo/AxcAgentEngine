"""Explicit host composition for integration fixtures. 集成夹具使用的显式宿主装配。"""

from inspect import signature

from axc_agent_engine.bundles.default import create_agent, create_host, create_runtime_kernel
from axc_agent_engine.extensions.strategy import ExecutionStrategyPlugin
from axc_agent_engine.plugins.general.reasoning.codeact.plugin import CodeActPlugin
from axc_agent_engine.plugins.general.reasoning.eo.plugin import EOPlugin
from axc_agent_engine.plugins.general.reasoning.por.plugin import PORPlugin
from axc_agent_engine.plugins.general.reasoning.ptc.plugin import PTCPlugin
from axc_agent_engine.plugins.general.reasoning.react.plugin import ReActPlugin
from axc_agent_engine.plugins.runtime.agent_runtime.agent import Agent
from axc_agent_engine.plugins.runtime.agent_runtime.executor import Executor
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry


def registry_with(*plugins):
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, PORPlugin, EOPlugin, CodeActPlugin, PTCPlugin, *plugins])
	return registry


def fixture_strategy(mode):
	from axc_agent_engine.plugins.general.reasoning.por.plugin import PORPlugin
	from axc_agent_engine.plugins.general.reasoning.react.plugin import ReActPlugin

	return ReActPlugin() if mode == "react_only" else PORPlugin(mode=mode)


def host_engine(*args, **kwargs):
	return create_host(*args, **kwargs)


def host_agent(*args, **kwargs):
	bound = signature(Agent).bind(*args, **kwargs)
	plugins = bound.arguments["plugins"]
	if not any(isinstance(p, ExecutionStrategyPlugin) for p in plugins):
		bound.arguments["plugins"] = [*plugins, fixture_strategy("auto")]
	return create_agent(*bound.args, **bound.kwargs)


def host_executor(*args, **kwargs):
	bound = signature(Executor).bind(*args, **kwargs)
	ctx = bound.arguments["ctx"]
	if ctx.services.capabilities is None:
		ctx.services.capabilities = create_runtime_kernel().scope
	if bound.arguments.get("strategy") is None:
		plugins = bound.arguments["plugin_manager"].plugins
		if not any(isinstance(p, ExecutionStrategyPlugin) for p in plugins):
			bound.arguments["strategy"] = fixture_strategy("auto")
	return Executor(*bound.args, **bound.kwargs)

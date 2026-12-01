"""Explicit host composition for integration fixtures. 集成夹具使用的显式宿主装配。"""

from dataclasses import replace
from inspect import signature

from axc_agent_engine.agent import Agent
from axc_agent_engine.core.executor import Executor
from axc_agent_engine.core.schema import PluginConfig
from axc_agent_engine.engine import AgentTemplate, Engine
from axc_agent_engine.plugins.strategies.por import PORPlugin
from axc_agent_engine.plugins.strategies.react import ReActPlugin
from axc_agent_engine.plugins.strategy import ExecutionStrategyPlugin
from tests.models import TextProvider


def fixture_strategy(mode):
	return ReActPlugin() if mode == "react_only" else PORPlugin(mode=mode)


class FixtureEngine(Engine):
	"""The test host explicitly opts into its default loop. 测试宿主显式选择自己的默认循环。"""

	def _instantiate_agent(self, template, models, mounts=None, metadata=None, overrides=None):
		config, _ = template._materialize(overrides)
		if models.utility is None and hasattr(models.default, "ask"):
			models = replace(models, utility=TextProvider(lambda prompt, **kw: models.default.ask(prompt, **kw)))
		declarations = self.plugin_registry
		configured = config.runtime.strategy or any(
			name in {"por", "react"}
			or (name in declarations and issubclass(declarations._registered_class(name), ExecutionStrategyPlugin))
			for name in config.plugins
		)
		if not configured:
			strategy = fixture_strategy("auto")
			if strategy.name not in declarations:
				declarations.register(type(strategy))
			plugins = {**config.plugins, strategy.name: PluginConfig(enabled=True, **strategy.inspection_settings())}
			if strategy.name == "por":
				plugins[strategy.name] = PluginConfig(enabled=True, mode=strategy.mode)
			config = config.model_copy(update={"plugins": plugins})
			template = AgentTemplate(self, template.path, config, template.system_prompt)
			overrides = None
		return super()._instantiate_agent(template, models, mounts, metadata, overrides)


def host_engine(*args, **kwargs):
	return FixtureEngine(*args, **kwargs)


def host_agent(*args, **kwargs):
	bound = signature(Agent).bind(*args, **kwargs)
	plugins = bound.arguments["plugins"]
	if not any(isinstance(p, ExecutionStrategyPlugin) for p in plugins):
		bound.arguments["plugins"] = [*plugins, fixture_strategy("auto")]
	return Agent(*bound.args, **bound.kwargs)


def host_executor(*args, **kwargs):
	bound = signature(Executor).bind(*args, **kwargs)
	if bound.arguments.get("strategy") is None:
		plugins = bound.arguments["plugin_manager"].plugins
		if not any(isinstance(p, ExecutionStrategyPlugin) for p in plugins):
			bound.arguments["strategy"] = fixture_strategy("auto")
	return Executor(*bound.args, **bound.kwargs)

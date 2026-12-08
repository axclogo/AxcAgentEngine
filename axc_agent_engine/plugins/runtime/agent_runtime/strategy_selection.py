"""Resolve the agent's execution driver. 选择 Agent 的执行策略。"""

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.errors import PluginInitError
from axc_agent_engine.extensions.strategy import ExecutionStrategyPlugin


def select_strategy(plugins: list[BasePlugin], name: str) -> tuple[ExecutionStrategyPlugin, str]:
	active: dict[str, ExecutionStrategyPlugin] = {}
	for plugin in plugins:
		if plugin.category != "strategy":
			continue
		if not isinstance(plugin, ExecutionStrategyPlugin):
			raise PluginInitError(f"Plugin {plugin.name} category strategy requires ExecutionStrategyPlugin")
		active[plugin.name] = plugin
	selected, reason = select_strategy_name(set(active), name)
	return active[selected], reason


def select_strategy_name(active: set[str], name: str) -> tuple[str, str]:
	if name:
		if name not in active:
			raise PluginInitError(f"Execution strategy {name} must be registered and enabled")
		return name, "explicit"
	if len(active) > 1:
		raise PluginInitError("Multiple execution strategies enabled; set runtime.strategy")
	if active:
		return next(iter(active)), "single_enabled"
	raise PluginInitError(
		"An execution strategy must be explicitly registered and enabled; none is enabled or it is disabled"
	)

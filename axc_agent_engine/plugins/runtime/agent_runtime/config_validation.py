"""Validate stored configuration without constructing plugins. 不构造插件即可校验待保存配置。"""

from typing import Any

from pydantic import ValidationError

from axc_agent_engine.extensions.config_schema import validate_plugin_config
from axc_agent_engine.extensions.config_validation import AgentConfigIssue
from axc_agent_engine.extensions.errors import ConfigError, NotFoundError, PluginInitError
from axc_agent_engine.extensions.registry import PluginRegistryPort
from axc_agent_engine.extensions.schema import AgentConfig
from axc_agent_engine.plugins.runtime.agent_runtime.strategy_selection import select_strategy_name


def strategy_configs(config: AgentConfig) -> dict:
	plugins = {name: value.model_dump() for name, value in config.plugins.items()}
	if config.runtime.strategy:
		selected = plugins.setdefault(config.runtime.strategy, {"enabled": True})
		configured = config.plugins.get(config.runtime.strategy)
		if configured is not None and "enabled" not in configured.model_fields_set:
			selected["enabled"] = True
		if not selected["enabled"]:
			raise PluginInitError(f"Execution strategy {config.runtime.strategy} is disabled")
	return plugins


def validate_agent_config(raw: dict[str, Any], registry: PluginRegistryPort) -> list[AgentConfigIssue]:
	try:
		config = AgentConfig.model_validate(raw)
	except ValidationError as exc:
		return [
			AgentConfigIssue(tuple(item["loc"]), item["type"], item["msg"])
			for item in exc.errors(include_input=False, include_url=False)
		]
	try:
		plugins = strategy_configs(config)
	except PluginInitError as exc:
		return [AgentConfigIssue(("runtime", "strategy"), "strategy_disabled", str(exc))]
	issues = []
	for name, value in plugins.items():
		try:
			validate_plugin_config(name, value, registry.get_plugin_config_schema(name))
		except (ConfigError, ValueError, NotFoundError) as exc:
			issues.append(AgentConfigIssue(("plugins", name), "plugin_config", str(exc)))
	active = {name for name, value in plugins.items() if value["enabled"]}
	for name in sorted(active):
		try:
			missing = set(registry.get_plugin_dependencies(name)) - active
			if missing:
				issues.append(AgentConfigIssue(("plugins", name), "disabled_dependency", ", ".join(sorted(missing))))
		except (NotFoundError, PluginInitError) as exc:
			issues.append(AgentConfigIssue(("plugins", name), "plugin_dependency", str(exc)))
	strategies = {
		name
		for name in active
		if registry.find_factory(name) is not None and registry.get_plugin_declaration(name).category == "strategy"
	}
	try:
		select_strategy_name(strategies, config.runtime.strategy)
	except PluginInitError as exc:
		issues.append(AgentConfigIssue(("runtime", "strategy"), "strategy_selection", str(exc)))
	return issues

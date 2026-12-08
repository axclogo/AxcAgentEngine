"""Plugin registry. 插件注册表。"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from copy import deepcopy

from axc_agent_engine.extensions.base import BasePlugin, validate_behavior_manifest
from axc_agent_engine.extensions.config_schema import (
	PluginConfigSchema,
	normalize_plugin_config_schema,
	validate_plugin_config,
)
from axc_agent_engine.extensions.declarations import PluginDeclaration
from axc_agent_engine.extensions.errors import ConfigError, NotFoundError, PluginInitError
from axc_agent_engine.extensions.run_request import require_identifier
from axc_agent_engine.extensions.strategy import ExecutionStrategyPlugin
from axc_agent_engine.kernel import PluginManifest

PluginFactory = Callable[[], BasePlugin]


class PluginRegistry:
	"""Engine 级插件注册表。 Engine-scoped plugin registry."""

	def __init__(self) -> None:
		self._factories: dict[str, PluginFactory] = {}
		self._classes: dict[str, type[BasePlugin]] = {}

	def register_plugin(self, plugin_cls: type[BasePlugin]) -> None:
		"""Register a plugin class. 注册插件类。"""
		if not isinstance(plugin_cls, type) or not issubclass(plugin_cls, BasePlugin):
			raise PluginInitError("Plugin class must inherit BasePlugin")
		self.register_factory(validate_behavior_manifest(plugin_cls).id, plugin_cls)

	def register_plugins(self, plugin_classes: Iterable[type[BasePlugin]]) -> None:
		"""Register multiple plugin classes. 批量注册插件类。"""
		for plugin_cls in plugin_classes:
			self.register_plugin(plugin_cls)

	def register_factory(
		self, name: str, factory: PluginFactory, *, plugin_cls: type[BasePlugin] | None = None
	) -> None:
		"""Register a factory with a static metadata class. 注册工厂及其静态元数据类，不调用工厂。"""
		if not isinstance(name, str) or not name:
			raise PluginInitError("Plugin name cannot be empty")
		if name in self._factories:
			raise PluginInitError(f"Duplicate plugin registered: {name}")
		if plugin_cls is None and isinstance(factory, type) and issubclass(factory, BasePlugin):
			plugin_cls = factory
		if not isinstance(plugin_cls, type) or not issubclass(plugin_cls, BasePlugin):
			raise PluginInitError("Factory must provide plugin_cls; it must inherit BasePlugin")
		if not callable(factory):
			raise PluginInitError("Plugin factory must be callable")
		manifest = validate_behavior_manifest(plugin_cls)
		if manifest.id != name:
			raise PluginInitError(f"Plugin name mismatch: config key {name}, plugin declares {plugin_cls.name}")
		self._schema_from_class(name, plugin_cls)
		self._declaration_from_class(plugin_cls)
		self._factories[name] = factory
		self._classes[name] = plugin_cls

	def create_plugin(self, name: str) -> BasePlugin:
		"""Create a registered plugin instance. 创建已注册插件实例。"""
		factory = self.get_factory(name)
		plugin = factory()
		self._validate_instance(name, plugin)
		if plugin.manifest != self._classes[name].manifest:
			raise PluginInitError(f"Factory {name} returned a different manifest")
		if not isinstance(plugin, self._classes[name]):
			raise PluginInitError(f"Factory {name} returned an instance outside its declared plugin_cls")
		return plugin

	def get_factory(self, name: str) -> PluginFactory:
		"""Return a plugin factory. 返回插件工厂。"""
		require_identifier(name, "plugin name")
		if name not in self._factories:
			raise NotFoundError(f"Plugin {name!r} is not registered")
		return self._factories[name]

	def find_factory(self, name: str) -> PluginFactory | None:
		"""Return a registered factory or None without constructing it. 返回工厂或 None，不创建实例且无副作用。"""
		require_identifier(name, "plugin name")
		return self._factories.get(name)

	def list_plugin_ids(self) -> list[str]:
		"""Return registered plugin names. 返回已注册插件名。"""
		return sorted(self._factories)

	def get_plugin_config_schema(self, plugin_name: str) -> PluginConfigSchema:
		"""Read a class schema without constructing a plugin. 直接读取类 Schema，不构造插件。"""
		return self._schema_from_class(plugin_name, self._registered_class(plugin_name))

	def list_plugin_config_schemas(self) -> dict[str, PluginConfigSchema]:
		"""Return schemas for all registered plugins. 返回所有已注册插件的配置 Schema。"""
		return {name: self.get_plugin_config_schema(name) for name in self.list_plugin_ids()}

	def get_plugin_declaration(self, plugin_name: str, config: dict | None = None) -> PluginDeclaration:
		"""Return complete metadata and config-dependent schemas without constructing plugins.
		不构造插件，返回完整元数据及配置相关 Schema。"""
		plugin_cls = self._registered_class(plugin_name)
		if config is not None:
			try:
				validate_plugin_config(plugin_name, config, self._schema_from_class(plugin_name, plugin_cls))
			except (ConfigError, ValueError) as exc:
				raise ConfigError(str(exc)) from exc
		return deepcopy(self._declaration_from_class(plugin_cls, config))

	def get_plugin_dependencies(self, plugin_name: str) -> list[str]:
		"""List transitive prerequisites in stable loader order, excluding self. 按稳定加载顺序列出全部前置插件，不含自身；同阶段同优先级按发现顺序。"""
		from axc_agent_engine.plugins.runtime.agent_runtime.loader import _validate_dependencies

		self._registered_class(plugin_name)
		pending = [plugin_name]
		seen: set[str] = set()
		classes: list[type[BasePlugin]] = []
		for name in pending:
			if name in seen:
				continue
			seen.add(name)
			plugin_cls = self._registered_class(name) if name in self._classes else None
			if plugin_cls is not None:
				classes.append(plugin_cls)
				pending.extend(plugin_cls.depends_on)
		_validate_dependencies(classes)
		return [plugin.name for plugin in classes if plugin.name != plugin_name]

	def _registered_class(self, name: str) -> type[BasePlugin]:
		require_identifier(name, "plugin name")
		if name not in self._classes:
			raise NotFoundError(f"Plugin {name!r} is not registered")
		return self._classes[name]

	@staticmethod
	def _declaration_from_class(plugin_cls: type[BasePlugin], config: dict | None = None) -> PluginDeclaration:
		category = plugin_cls.category
		if (category == "strategy") != issubclass(plugin_cls, ExecutionStrategyPlugin):
			raise PluginInitError(f"Plugin {plugin_cls.name} category does not match its strategy contract")
		return plugin_cls.declaration_for(config)

	def __contains__(self, name: str) -> bool:
		return name in self._factories

	def get_plugin_manifest(self, plugin_name: str) -> PluginManifest:
		"""Expose the immutable manifest without constructing plugins. 不构造插件，直接提供不可变清单。"""
		return self._registered_class(plugin_name).manifest

	@staticmethod
	def _validate_instance(config_name: str, plugin: BasePlugin) -> None:
		if not isinstance(plugin, BasePlugin):
			raise PluginInitError(f"Registered plugin {config_name} must inherit BasePlugin")
		if plugin.name != config_name:
			raise PluginInitError(f"Plugin name mismatch: config key {config_name}, plugin declares {plugin.name}")
		PluginRegistry._declaration_from_class(type(plugin))
		if plugin.config_schema is None:
			raise PluginInitError(f"Registered plugin {config_name} must declare config_schema")

	@staticmethod
	def _schema_from_class(name: str, plugin_cls: type[BasePlugin]) -> PluginConfigSchema:
		if plugin_cls.config_schema is None:
			raise PluginInitError(f"Registered plugin {name} must declare config_schema")
		try:
			return normalize_plugin_config_schema(plugin_cls.config_schema)
		except (TypeError, ValueError) as exc:
			raise PluginInitError(f"Plugin {name} config_schema is invalid: {exc}") from exc

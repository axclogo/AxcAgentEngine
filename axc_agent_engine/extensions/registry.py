"""Public behavior-plugin registry contract. 行为插件注册表的公共契约。"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Protocol

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import PluginConfigSchema
from axc_agent_engine.extensions.declarations import PluginDeclaration
from axc_agent_engine.kernel import PluginManifest

PluginFactory = Callable[[], BasePlugin]


class PluginRegistryPort(Protocol):
	def register(self, plugin_cls: type[BasePlugin]) -> None: ...

	def register_many(self, plugin_classes: Iterable[type[BasePlugin]]) -> None: ...

	def register_factory(
		self, name: str, factory: PluginFactory, *, plugin_cls: type[BasePlugin] | None = None
	) -> None: ...

	def create(self, name: str) -> BasePlugin | None: ...

	def get(self, name: str) -> PluginFactory | None: ...

	def names(self) -> list[str]: ...

	def get_plugin_config_schema(self, plugin_name: str) -> PluginConfigSchema: ...

	def list_plugin_config_schemas(self) -> dict[str, PluginConfigSchema]: ...

	def get_plugin_manifest(self, plugin_name: str) -> PluginManifest: ...

	def get_plugin_declaration(self, plugin_name: str) -> PluginDeclaration: ...

	def get_plugin_dependencies(self, plugin_name: str) -> list[str]: ...

	def __contains__(self, name: str) -> bool: ...

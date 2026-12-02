"""Explicit service composition and Agent tool registration. 显式服务装配与 Agent 工具注册。"""

from pathlib import Path

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.kernel import Plugin, Scope, load_manifest

from .contracts import PROCESSING, TRANSFORMS, MediaTransformPort, ProcessingPort
from .tools import CAPABILITIES, DECLARATIONS, tools


def processing_plugin(service: ProcessingPort) -> Plugin:
	def setup(scope: Scope) -> None:
		scope.provide(PROCESSING, service)

	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "runtime")
	return Plugin(manifest, setup, services=(PROCESSING,))


class MediaProcessingPlugin(BasePlugin):
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "behavior")
	services = (PROCESSING,)
	config_schema = config_schema(manifest.id, manifest.name, manifest.description, [])
	tool_declarations = DECLARATIONS
	capability_declarations = CAPABILITIES
	supports_session_fork = False

	def initialize(self, config, plugin_ctx):
		super().initialize(config, plugin_ctx)
		self._service = plugin_ctx.capabilities.require(PROCESSING)

	def get_tools(self):
		return tools(self._service)


def transforms_plugin(service: MediaTransformPort) -> Plugin:
	def setup(scope: Scope) -> None:
		scope.provide(TRANSFORMS, service)

	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "transforms_runtime")
	return Plugin(manifest, setup, services=(TRANSFORMS,))

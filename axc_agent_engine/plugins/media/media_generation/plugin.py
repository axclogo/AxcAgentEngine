"""Explicit service composition and Agent tool registration. 显式服务装配与 Agent 工具注册。"""

from pathlib import Path

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.kernel import Plugin, Scope, load_manifest

from .contracts import GENERATION, GENERATION_BATCHES, GenerationBatchPort, GenerationPort
from .tools import CAPABILITIES, DECLARATIONS, tools


def generation_plugin(service: GenerationPort) -> Plugin:
	def setup(scope: Scope) -> None:
		scope.provide(GENERATION, service)

	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "runtime")
	return Plugin(manifest, setup, services=(GENERATION,))


class MediaGenerationPlugin(BasePlugin):
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "behavior")
	services = (GENERATION, GENERATION_BATCHES)
	config_schema = config_schema(manifest.id, manifest.name, manifest.description, [])
	tool_declarations = DECLARATIONS
	capability_declarations = CAPABILITIES
	supports_session_fork = False

	def initialize(self, config, plugin_ctx):
		super().initialize(config, plugin_ctx)
		self._jobs = plugin_ctx.capabilities.require(GENERATION)
		self._batches = plugin_ctx.capabilities.require(GENERATION_BATCHES)

	def get_tools(self):
		return tools(self._jobs, self._batches)


def generation_batches_plugin(service: GenerationBatchPort) -> Plugin:
	def setup(scope: Scope) -> None:
		scope.provide(GENERATION_BATCHES, service)

	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "batches_runtime")
	return Plugin(manifest, setup, services=(GENERATION_BATCHES,))

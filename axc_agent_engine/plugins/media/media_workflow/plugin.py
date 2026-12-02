"""Explicit recipe service composition. 显式配方服务装配。"""

from pathlib import Path

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.kernel import Plugin, load_manifest
from axc_agent_engine.plugins.media.media_generation.contracts import GENERATION
from axc_agent_engine.plugins.media.media_processing.contracts import PROCESSING, TRANSFORMS

from .contracts import WORKFLOWS
from .service import MediaWorkflow, RecipeServices
from .tools import CAPABILITIES, DECLARATIONS, tools


def workflows_plugin(store):
	def setup(scope):
		services = RecipeServices(scope.require(GENERATION), scope.require(PROCESSING), scope.require(TRANSFORMS))
		service = MediaWorkflow(store, services)
		scope.before_close(service.close)
		scope.provide(WORKFLOWS, service)

	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "runtime")
	return Plugin(manifest, setup, services=(WORKFLOWS, GENERATION, PROCESSING, TRANSFORMS))


class MediaWorkflowPlugin(BasePlugin):
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "behavior")
	services = (WORKFLOWS,)
	config_schema = config_schema(manifest.id, manifest.name, manifest.description, [])
	tool_declarations = DECLARATIONS
	capability_declarations = CAPABILITIES
	supports_session_fork = False

	def initialize(self, config, plugin_ctx):
		super().initialize(config, plugin_ctx)
		self._service = plugin_ctx.capabilities.require(WORKFLOWS)

	def get_tools(self):
		return tools(self._service)

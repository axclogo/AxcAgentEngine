"""Explicit service composition and Agent tool registration. 显式服务装配与 Agent 工具注册。"""

from pathlib import Path

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.kernel import Plugin, Scope, load_manifest
from axc_agent_engine.plugins.media.media_generation.contracts import GENERATION
from axc_agent_engine.plugins.media.media_processing.contracts import PROCESSING
from axc_agent_engine.plugins.media.media_review.contracts import REVIEW
from axc_agent_engine.plugins.video.video_project.contracts import PROJECTS

from .contracts import PRODUCTION
from .service import ProductionService, ProductionServices
from .store import SQLiteProductionStore
from .tools import CAPABILITIES, DECLARATIONS, tools


def production_plugin(store: SQLiteProductionStore) -> Plugin:
	def setup(scope: Scope) -> None:
		services = ProductionServices(
			scope.require(PROJECTS), scope.require(GENERATION), scope.require(PROCESSING), scope.require(REVIEW)
		)
		service = ProductionService(store, services)
		scope.before_close(service.close)
		scope.provide(PRODUCTION, service)

	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "runtime")
	return Plugin(
		manifest,
		setup,
		services=(
			PRODUCTION,
			PROJECTS,
			GENERATION,
			PROCESSING,
			REVIEW,
		),
	)


class VideoProductionPlugin(BasePlugin):
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "behavior")
	services = (PRODUCTION,)
	config_schema = config_schema(manifest.id, manifest.name, manifest.description, [])
	tool_declarations = DECLARATIONS
	capability_declarations = CAPABILITIES
	supports_session_fork = False

	def initialize(self, config, plugin_ctx):
		super().initialize(config, plugin_ctx)
		self._service = plugin_ctx.capabilities.require(PRODUCTION)

	def get_tools(self):
		return tools(self._service)

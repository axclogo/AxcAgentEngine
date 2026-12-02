"""Optional asset-library composition. 可选素材库装配。"""

from pathlib import Path

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.kernel import Plugin, load_manifest
from axc_agent_engine.plugins.media.media_processing.contracts import PROCESSING

from .contracts import ASSETS
from .service import AssetLibrary
from .tools import CAPABILITIES, DECLARATIONS, tools


def assets_plugin(store):
	def setup(scope):
		service = AssetLibrary(store, scope.require(PROCESSING))
		scope.before_close(service.close)
		scope.provide(ASSETS, service)

	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "runtime")
	return Plugin(manifest, setup, services=(ASSETS, PROCESSING))


class MediaAssetsPlugin(BasePlugin):
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "behavior")
	services = (ASSETS,)
	config_schema = config_schema(manifest.id, manifest.name, manifest.description, [])
	tool_declarations = DECLARATIONS
	capability_declarations = CAPABILITIES
	supports_session_fork = False

	def initialize(self, config, plugin_ctx):
		super().initialize(config, plugin_ctx)
		self._service = plugin_ctx.capabilities.require(ASSETS)

	def get_tools(self):
		return tools(self._service)

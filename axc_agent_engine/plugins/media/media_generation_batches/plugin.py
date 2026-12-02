"""Optional Agent tools over a declared media service. 通过声明媒体服务提供可选 Agent 工具。"""

from pathlib import Path

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.declarations import CapabilityDeclaration
from axc_agent_engine.kernel import load_manifest
from axc_agent_engine.plugins.media.media_generation.contracts import GENERATION_BATCHES

from .tools import DECLARATIONS as BATCH_DECLARATIONS
from .tools import tools as batch_tools

CAPABILITIES = (
	CapabilityDeclaration("media_generation_read", "safe"),
	CapabilityDeclaration("media_generation_write", "moderate"),
)


class GenerationBatchesPlugin(BasePlugin):
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "behavior")
	services = (GENERATION_BATCHES,)
	config_schema = config_schema(manifest.id, manifest.name, manifest.description, [])
	tool_declarations = BATCH_DECLARATIONS
	capability_declarations = CAPABILITIES
	supports_session_fork = False

	def initialize(self, config, plugin_ctx):
		super().initialize(config, plugin_ctx)
		self._service = plugin_ctx.capabilities.require(GENERATION_BATCHES)

	def get_tools(self):
		return batch_tools(self._service)

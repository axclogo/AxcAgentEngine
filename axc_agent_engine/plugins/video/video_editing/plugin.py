"""Explicit editor protocol service and behavior entries. 显式编辑协议服务与行为入口。"""

from pathlib import Path

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.declarations import CapabilityDeclaration
from axc_agent_engine.kernel import load_manifest
from axc_agent_engine.plugins.video.video_project.contracts import EDITING

from .tools import DECLARATIONS, tools


class VideoEditingPlugin(BasePlugin):
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "behavior")
	services = (EDITING,)
	config_schema = config_schema(manifest.id, manifest.name, manifest.description, [])
	tool_declarations = DECLARATIONS
	capability_declarations = (
		CapabilityDeclaration("video_project_read", "safe"),
		CapabilityDeclaration("video_project_write", "moderate"),
	)
	supports_session_fork = False

	def initialize(self, config, plugin_ctx):
		super().initialize(config, plugin_ctx)
		self._service = plugin_ctx.capabilities.require(EDITING)

	def get_tools(self):
		return tools(self._service)

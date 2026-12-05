"""Graph retrieval and governed edits. 图谱检索与受约束的编辑。"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.kernel import load_manifest
from axc_agent_engine.plugins.general.context.graph._config import GraphConfig
from axc_agent_engine.plugins.general.context.graph._service import GraphService
from axc_agent_engine.plugins.general.context.graph.audit import GraphAuditRecorder
from axc_agent_engine.plugins.general.context.graph.config_schema import GRAPH_CONFIG_SCHEMA
from axc_agent_engine.plugins.general.context.graph.declarations import CAPABILITY_DECLARATIONS, TOOL_DECLARATIONS
from axc_agent_engine.plugins.general.context.graph.presenter import GraphPresenter
from axc_agent_engine.plugins.general.context.graph.tool_factory import GraphToolFactory
from axc_agent_engine.plugins.general.context.graph.tool_handlers import GraphToolHandlers

if TYPE_CHECKING:
	from axc_agent_engine.extensions.context import PluginContext


class GraphPlugin(BasePlugin):
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	priority = 20
	config_schema = GRAPH_CONFIG_SCHEMA
	tool_declarations = TOOL_DECLARATIONS
	capability_declarations = CAPABILITY_DECLARATIONS

	def initialize(self, config: dict, plugin_ctx: PluginContext) -> None:
		super().initialize(config, plugin_ctx)
		graph_config = GraphConfig.from_dict(config)
		store_resource = "graph.store"
		store = plugin_ctx.resources.get(store_resource)
		if store is None:
			raise ValueError("graph plugin requires mounts['graph.store']")
		self._service = GraphService(graph_config, store)
		presenter = GraphPresenter(graph_config, plugin_ctx)
		audit_recorder = GraphAuditRecorder(graph_config)
		handlers = GraphToolHandlers(self._service, presenter, audit_recorder)
		self._tool_factory = GraphToolFactory(graph_config, handlers.tools())

	def get_tools(self) -> list[ToolDefinition]:
		return self._tool_factory.tools()

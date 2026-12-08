"""Graph retrieval and governed edits. 图谱检索与受约束的编辑。"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.declarations import ToolDeclaration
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
	category = "resource"
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	priority = 20
	config_schema = GRAPH_CONFIG_SCHEMA
	tool_declarations = TOOL_DECLARATIONS
	capability_declarations = CAPABILITY_DECLARATIONS
	required_resources = ("graph.store",)

	@classmethod
	def tool_declarations_for(cls, config: dict) -> tuple[ToolDeclaration, ...]:
		limit = config.get("default_limit", 20)
		declarations = []
		for item in TOOL_DECLARATIONS:
			parameters = deepcopy(item.parameters)
			if "limit" in parameters.get("properties", {}):
				parameters["properties"]["limit"]["default"] = limit
			declarations.append(replace(item, parameters=parameters))
		return tuple(declarations)

	def initialize(self, config: dict, plugin_ctx: PluginContext) -> None:
		super().initialize(config, plugin_ctx)
		self._set_declaration_context(config)
		graph_config = GraphConfig.from_dict(config)
		store = plugin_ctx.resources.require("graph.store")
		self._service = GraphService(graph_config, store)
		presenter = GraphPresenter(graph_config, plugin_ctx)
		audit_recorder = GraphAuditRecorder(graph_config)
		handlers = GraphToolHandlers(self._service, presenter, audit_recorder)
		self._tool_factory = GraphToolFactory(self.get_tool_declarations(), handlers.tools())

	def get_tools(self) -> list[ToolDefinition]:
		return self._tool_factory.tools()

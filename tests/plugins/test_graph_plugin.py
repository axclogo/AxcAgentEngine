from __future__ import annotations

import pytest

from axc_agent_engine.extensions import PluginContext
from axc_agent_engine.extensions.resources import ResourceNotFoundError, ResourceRegistry
from axc_agent_engine.plugins.general.context.graph.plugin import GraphPlugin


def test_graph_plugin_requires_mounted_store():
	plugin = GraphPlugin()

	with pytest.raises(ResourceNotFoundError, match="graph.store"):
		plugin.initialize({}, PluginContext(resources=ResourceRegistry()))

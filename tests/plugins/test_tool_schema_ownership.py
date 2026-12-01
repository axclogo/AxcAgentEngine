"""Definition factories preserve fresh schemas and bound handlers. 定义工厂保留独立 Schema 与绑定处理器。"""

from copy import deepcopy

import pytest

from axc_agent_engine.plugins.builtin.builtin_tools.tool_definitions import builtin_tool_definitions
from axc_agent_engine.plugins.builtin.graph.config import GraphConfig
from axc_agent_engine.plugins.builtin.graph.tool_factory import GraphToolFactory
from axc_agent_engine.plugins.builtin.memory.plugin import MemoryPlugin
from axc_agent_engine.plugins.builtin.skill.plugin import SkillPlugin


def definitions(kind):
	if kind == "builtin":
		return list(builtin_tool_definitions().values())
	plugin = MemoryPlugin() if kind == "memory" else SkillPlugin()
	return plugin.get_tools()


@pytest.mark.parametrize("kind", ["builtin", "memory", "skill"])
def test_tool_schemas_are_fresh_across_instances_and_invocations(kind):
	first, second = definitions(kind), definitions(kind)
	assert len({tool.name for tool in first}) == len(first)
	assert [tool.name for tool in first] == [tool.name for tool in second]
	for left, right in zip(first, second, strict=True):
		before = deepcopy(right.parameters)
		assert left.parameters == before
		left.parameters["properties"]["injected"] = {"type": "string"}
		assert right.parameters == before
		assert left.execute is not None and right.execute is not None
		assert (left.capability, left.risk_level, left.is_read_only) == (
			right.capability,
			right.risk_level,
			right.is_read_only,
		)
		if kind != "builtin":
			assert left.execute.__self__ is not right.execute.__self__


def test_graph_schema_defaults_and_handlers_belong_to_the_factory():
	class Handlers(dict):
		def __missing__(self, name):
			async def execute(args, context):
				return name

			self[name] = execute
			return execute

	left_handlers, right_handlers = Handlers(), Handlers()
	left = GraphToolFactory(GraphConfig(default_limit=7), left_handlers)
	right = GraphToolFactory(GraphConfig(default_limit=31), right_handlers)
	first, second = left.tools(), right.tools()
	for item in first:
		assert item.execute is left_handlers[item.name]
		assert item.execute is not right_handlers[item.name]
	first[0].parameters["properties"]["limit"]["default"] = 999
	assert left.tools()[0].parameters["properties"]["limit"]["default"] == 7
	assert second[0].parameters["properties"]["limit"]["default"] == 31

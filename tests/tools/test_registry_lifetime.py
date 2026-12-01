"""Registry ownership revokes every run overlay. 注册表所有权撤销全部运行覆盖层。"""

import pytest

from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.tool_runtime.tools.registry import ToolRegistry


async def _run(arguments, context):
	return ToolOutput.text("ok")


def _tool(name, read_only=True):
	return ToolDefinition(name=name, description=name, display_name=name, is_read_only=read_only, execute=_run)


def test_closing_owner_revokes_nested_overlays_and_rejects_late_registration():
	owner = ToolRegistry()
	owner.register(_tool("read"))
	first = owner.for_run([_tool("first")])
	second = first.for_run([_tool("second")])
	owner.close()
	for registry in (owner, first, second):
		assert registry.get_all() == []
		with pytest.raises(RuntimeError, match="closed"):
			registry.register_late(_tool("late"))
		with pytest.raises(RuntimeError, match="closed"):
			registry.for_run([])


def test_read_only_overlay_has_no_knowledge_of_task_tool_names():
	owner = ToolRegistry()
	owner.register_many([_tool("read"), _tool("write", False)])
	overlay = owner.read_only_overlay(_tool("approve_custom_operation", False))
	assert {tool.name for tool in overlay.get_all()} == {"read", "approve_custom_operation"}
	for tool in (_tool("write_again", False), _tool("approve_custom_operation", False)):
		with pytest.raises(ValueError, match="reserved operation"):
			overlay.register_late(tool)
	overlay.close()
	assert owner.count == 2

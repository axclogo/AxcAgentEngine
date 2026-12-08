"""Registry ownership revokes every run overlay. 注册表所有权撤销全部运行覆盖层。"""

import pytest

from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.runtime.tool_runtime.tools.registry import ToolRegistry
from tests.tooling import declared_tool


async def _run(arguments, context):
	return ToolOutput.text("ok")


def test_repeated_overlay_close_preserves_owner_aliases():
	owner = ToolRegistry()
	owner.register(_tool("service.read"))
	overlay = owner.for_run([_tool("temporary")])
	overlay.close()
	overlay.close()
	assert owner.resolve_name("service_read") == "service.read"
	assert owner.get("service_read").name == "service.read"
	assert owner.get("temporary") is None
	owner.close()


def _tool(name, read_only=True):
	return declared_tool(name=name, description=name, display_name=name, is_read_only=read_only, execute=_run)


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


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize("name", ["", " ", None])
def test_missing_name_rejected_without_changing_registry(late, name):
	from axc_agent_engine.extensions.errors import SchemaError

	registry = ToolRegistry()
	registry.register(_tool("existing"))
	before = registry.registration_log()
	if late:
		registry.freeze()
	register = registry.register_late if late else registry.register
	invalid = declared_tool(name="invalid", display_name="Invalid")
	object.__setattr__(invalid.declaration, "name", name)
	with pytest.raises(SchemaError, match="non-empty name"):
		register(invalid)
	assert [tool.name for tool in registry.get_all()] == ["existing"]
	assert registry.schema_version == 1
	assert registry.registration_log() == before


@pytest.mark.parametrize("late", [False, True])
def test_alias_failure_leaves_no_partial_registration(late):
	from axc_agent_engine.extensions.tool_names import ToolNameMappingConfig, ToolNameMappingError

	registry = ToolRegistry(ToolNameMappingConfig(collision="error"))
	registry.register(_tool("a.b"))
	before = registry.registration_log()
	if late:
		registry.freeze()
	register = registry.register_late if late else registry.register
	with pytest.raises(ToolNameMappingError, match="collision"):
		register(_tool("a/b"))
	assert [tool.name for tool in registry.get_all()] == ["a.b"]
	assert registry.get("a/b") is None
	assert registry.resolve_name("a_b") == "a.b"
	assert registry.schema_version == 1
	assert registry.registration_log() == before
	register(_tool("other"))
	assert registry.schema_version == 2


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize(
	"schema",
	[
		{"type": "object", "properties": {"optional": {"type": "str"}}},
		{"type": "object", "properties": {"optional": {"type": ["string", "unknown"]}}},
		{"type": "object", "properties": {"optional": {"type": []}}},
		{"type": "object", "properties": {"config": {"type": "object", "properties": {"mode": {"type": "str"}}}}},
		{"type": "object", "properties": {"optional": {"enum": 1}}},
		{"type": "object", "required": "optional"},
	],
)
def test_invalid_schema_does_not_publish_or_reserve_alias(late, schema):
	from axc_agent_engine.extensions.errors import SchemaError
	from axc_agent_engine.extensions.tool_names import ToolNameMappingConfig

	registry = ToolRegistry(ToolNameMappingConfig(collision="error"))
	registry.register(_tool("existing"))
	before = registry.registration_log()
	if late:
		registry.freeze()
	register = registry.register_late if late else registry.register
	invalid = _tool("a.b")
	object.__setattr__(invalid.declaration, "parameters", schema)
	with pytest.raises(SchemaError, match="Invalid tool parameter schema"):
		register(invalid)
	assert [tool.name for tool in registry.get_all()] == ["existing"]
	assert registry.schema_version == 1
	assert registry.registration_log() == before
	register(_tool("a/b"))
	assert registry.resolve_name("a_b") == "a/b"

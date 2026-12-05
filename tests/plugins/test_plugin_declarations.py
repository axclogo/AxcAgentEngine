from tests.knowledge import EmptyKnowledgeIndex

"""Host-facing static metadata contracts. 面向宿主的静态声明契约。"""

from dataclasses import FrozenInstanceError, asdict, replace
from unittest.mock import Mock

import pytest

from axc_agent_engine.bundles.builtin import BUILTIN_PLUGINS
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.errors import PluginInitError
from axc_agent_engine.extensions.resources import ResourceRegistry
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.strategy import StrategyRuntime
from axc_agent_engine.extensions.tool import tool
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.host import CapabilityDeclaration, LocalPythonProgramExecutor, PluginDeclaration, ToolDeclaration
from axc_agent_engine.plugins.general.context.graph.host import InMemoryGraphStore
from axc_agent_engine.plugins.runtime.agent_runtime.loader import load_plugins
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
from axc_agent_engine.plugins.runtime.program_runtime.execution import ProgramExecution
from axc_agent_engine.plugins.runtime.tool_runtime.tools.registry import ToolRegistry
from tests.manifests import behavior_manifest


@pytest.fixture
def declaration_context(plugin_ctx):
	plugin_ctx.resources = ResourceRegistry(
		{
			"graph.store": InMemoryGraphStore(),
			"program.executor": LocalPythonProgramExecutor(),
			"skill.catalog": {"skills": [{"name": "demo", "description": "测试技能", "content": "测试内容"}]},
			"knowledge.index": EmptyKnowledgeIndex(),
		}
	)
	return plugin_ctx


def assert_tool_declarations(plugin, declaration):
	declared = {item.name: item for item in declaration.tools}
	capabilities = {item.name for item in declaration.capabilities}
	registry = ToolRegistry()
	for actual in plugin.get_tools():
		assert actual.name in declared
		expected = declared[actual.name]
		assert actual.description == expected.description
		assert actual.description != expected.display_name
		assert not any("\u4e00" <= char <= "\u9fff" for char in actual.description)
		assert (actual.display_name, actual.capability, actual.risk_level) == (
			expected.display_name,
			expected.capability,
			expected.risk_level,
		)
		assert any("\u4e00" <= char <= "\u9fff" for char in actual.display_name)
		assert not actual.capability or actual.capability in capabilities
		registry.register(actual)


@pytest.mark.parametrize("name", BUILTIN_PLUGINS)
async def test_all_builtin_default_tools_match_class_declarations(name, declaration_context):
	plugin_cls = BUILTIN_PLUGINS[name]
	registry = PluginRegistry()
	registry.register_plugin(plugin_cls)
	declaration = registry.get_plugin_declaration(name)
	assert "tool_declarations" in plugin_cls.__dict__
	assert "capability_declarations" in plugin_cls.__dict__
	assert declaration.depends_on == tuple(plugin_cls.depends_on)
	plugin = plugin_cls()
	try:
		plugin.initialize({}, declaration_context)
		assert_tool_declarations(plugin, declaration)
	finally:
		await plugin.close()


@pytest.mark.parametrize("mode", ["codeact", "ptc"])
def test_run_scoped_program_tool_matches_static_declaration(mode):
	plugin = BUILTIN_PLUGINS[mode]
	settings = {field.key: field.default for field in plugin.config_schema.fields}
	execution = ProgramExecution(Mock(spec=StrategyRuntime), LocalPythonProgramExecutor(), mode, settings)
	actual = execution.definition()
	expected = plugin.tool_declarations[0]
	for field in ("name", "description", "display_name", "capability", "risk_level"):
		assert getattr(actual, field) == getattr(expected, field)


@pytest.mark.parametrize(
	"name,config",
	[
		("builtin_tools", {"load": [], "defer": ["shell"]}),
		("collaboration", {"expose_agent_list": True}),
		("collaboration", {"expose_agent_list": False}),
		("sessions", {"allow_create": False, "allow_operate": False}),
		("skill", {"allow_scripts": False}),
	],
)
async def test_config_gated_tools_remain_declared(name, config, declaration_context):
	registry = PluginRegistry()
	plugin_cls = BUILTIN_PLUGINS[name]
	registry.register_plugin(plugin_cls)
	plugin = plugin_cls()
	if name == "collaboration":
		declaration_context.resources.register("orchestration", object())
	if name == "builtin_tools":
		config["load"] = [item.name for item in plugin_cls.tool_declarations if item.loadable]
	try:
		plugin.initialize(config, declaration_context)
		assert_tool_declarations(plugin, registry.get_plugin_declaration(name))
		if name == "builtin_tools":
			assert {item.name for item in plugin.get_tools()} == {item.name for item in plugin_cls.tool_declarations}
		if name == "collaboration":
			actual_names = {item.name for item in plugin.get_tools()}
			declared_names = {item.name for item in plugin_cls.tool_declarations}
			assert declared_names - actual_names == (set() if config["expose_agent_list"] else {"agent_list"})
	finally:
		await plugin.close()


def test_static_discovery_never_constructs_plugins(monkeypatch):
	def forbidden(*args, **kwargs):
		raise AssertionError("static discovery constructed a plugin")

	registry = PluginRegistry()
	for plugin_cls in BUILTIN_PLUGINS.values():
		monkeypatch.setattr(plugin_cls, "__init__", forbidden)
		registry.register_plugin(plugin_cls)
	for name in registry.list_plugin_ids():
		assert registry.get_plugin_declaration(name).name == name
		assert registry.get_plugin_dependencies(name) == []
		assert registry.get_plugin_config_schema(name).plugin_name == name
	assert len(registry.list_plugin_config_schemas()) == len(BUILTIN_PLUGINS)


def metadata_plugin(name, dependencies=(), *, priority=50, phase="core"):
	return type(
		name,
		(BasePlugin,),
		{
			"manifest": behavior_manifest(name, name="测试插件", dependencies=dependencies),
			"priority": priority,
			"phase": phase,
			"config_schema": config_schema(name, "测试插件", "声明测试", []),
		},
	)


def test_dependencies_include_transitive_diamond_and_loader_order(plugin_ctx):
	registry = PluginRegistry()
	registry.register_plugins(
		[
			metadata_plugin("root", ["late", "early", "peer"]),
			metadata_plugin("late", ["base"], priority=1, phase="post"),
			metadata_plugin("early", ["base"], priority=80, phase="pre"),
			metadata_plugin("peer", priority=20),
			metadata_plugin("base", priority=10),
			metadata_plugin("unrelated", ["missing"]),
		]
	)
	assert registry.get_plugin_dependencies("base") == []
	assert registry.get_plugin_dependencies("late") == ["base"]
	ordered = registry.get_plugin_dependencies("root")
	assert ordered == ["base", "early", "peer", "late"]
	plugins = load_plugins(
		{name: {"enabled": True} for name in ["root", "late", "early", "peer", "base"]}, plugin_ctx, registry
	)
	assert [p.name for p in plugins] == ordered + ["root"]
	assert registry.get_plugin_declaration("root").depends_on == ("late", "early", "peer")


@pytest.mark.parametrize(
	"dependencies,match",
	[
		({"root": ["missing"]}, "depends on missing"),
		({"root": ["child"], "child": ["missing"]}, "depends on missing"),
		({"root": ["a"], "a": ["b"], "b": ["a"]}, "Circular plugin dependency"),
	],
)
def test_dependency_errors_reuse_loader_validation(dependencies, match, plugin_ctx):
	registry = PluginRegistry()
	registry.register_plugins(metadata_plugin(name, deps) for name, deps in dependencies.items())
	with pytest.raises(PluginInitError, match=match) as static:
		registry.get_plugin_dependencies("root")
	with pytest.raises(PluginInitError, match=match) as runtime:
		load_plugins({name: {"enabled": True} for name in dependencies}, plugin_ctx, registry)
	assert str(static.value) == str(runtime.value)


def test_unknown_plugins_fail_and_factory_metadata_is_explicit():
	registry = PluginRegistry()
	for method in (registry.get_plugin_declaration, registry.get_plugin_dependencies):
		with pytest.raises(NotFoundError, match="not registered"):
			method("missing")
	plugin_cls = metadata_plugin("factory")
	calls = []

	def factory():
		calls.append(True)
		return plugin_cls()

	with pytest.raises(PluginInitError, match="provide plugin_cls"):
		registry.register_factory("factory", factory)
	registry.register_factory("factory", factory, plugin_cls=plugin_cls)
	assert registry.get_plugin_declaration("factory").name == "factory"
	assert calls == []
	assert isinstance(registry.create_plugin("factory"), plugin_cls)
	assert calls == [True]


@pytest.mark.parametrize("label", ["", " ", "\n\t", None, 123])
@pytest.mark.parametrize("late", [False, True])
def test_registration_rejects_empty_or_invalid_display_name(label, late):
	registry = ToolRegistry()
	definition = ToolDefinition(name="invalid", display_name=label)
	with pytest.raises(ValueError, match="display_name"):
		if late:
			registry.freeze()
			registry.register_late(definition, plugin_name="test", reason="test")
		else:
			registry.register(definition)
	assert registry.get("invalid") is None


def test_decorator_preserves_display_name_without_changing_model_schema():
	@tool(name="echo", display_name="回声")
	async def echo(text: str) -> ToolOutput:
		return ToolOutput.text(text)

	definition = echo.tool_definition
	registry = ToolRegistry()
	registry.register(definition)
	assert registry.get("echo").display_name == "回声"
	assert "display_name" not in definition.to_openai_schema()["function"]


def test_risk_metadata_is_explicit_and_not_an_authorization_policy():
	registry = PluginRegistry()
	registry.register_plugins(BUILTIN_PLUGINS.values())
	caps = {
		cap.name: cap.risk_level
		for name in registry.list_plugin_ids()
		for cap in registry.get_plugin_declaration(name).capabilities
	}
	for name in ("agent_call", "memory_read", "memory_write", "memory_delete", "trace_read", "output_validation"):
		assert caps[name] == "safe"
	for name in ("shell", "python_exec", "pip_install", "file_write", "http_request"):
		assert caps[name] == "dangerous"
	mcp = registry.get_plugin_declaration("mcp")
	assert mcp.dynamic_tools is True
	assert mcp.tools == () and mcp.capabilities == ()
	assert all(
		not registry.get_plugin_declaration(name).dynamic_tools for name in registry.list_plugin_ids() if name != "mcp"
	)
	memory = registry.get_plugin_declaration("memory")
	assert next(item for item in memory.tools if item.name == "memory_delete").risk_level == "dangerous"
	assert asdict(memory)["name"] == "memory"
	with pytest.raises(FrozenInstanceError):
		memory.name = "changed"


@pytest.mark.parametrize(
	"changes,match",
	[
		(
			{"tools": (ToolDeclaration("tool", "工具", "missing", description="Return execution statistics."),)},
			"undeclared capability",
		),
		(
			{"tools": (ToolDeclaration("tool", "工具", description="Return execution statistics."),) * 2},
			"duplicate tools",
		),
		({"capabilities": (CapabilityDeclaration("cap", "safe"),) * 2}, "duplicate capabilities"),
		(
			{"tools": [ToolDeclaration("tool", "工具", description="Return execution statistics.")]},
			"tuple of ToolDeclaration",
		),
		({"capabilities": ("cap",)}, "tuple of CapabilityDeclaration"),
		({"dynamic_tools": "yes"}, "must be a boolean"),
		({"depends_on": (" ",)}, "non-empty string"),
	],
)
def test_invalid_plugin_declarations_fail(changes, match):
	valid = PluginDeclaration("test", "测试", (), (), ())
	with pytest.raises(PluginInitError, match=match):
		replace(valid, **changes)


@pytest.mark.parametrize("risk", ["blocked", "", "unknown", None])
def test_invalid_declaration_risk_fails(risk):
	with pytest.raises(PluginInitError, match="risk_level"):
		CapabilityDeclaration("cap", risk)
	with pytest.raises(PluginInitError, match="risk_level"):
		ToolDeclaration("tool", "工具", risk_level=risk, description="Return execution statistics.")


async def test_mcp_dynamic_tools_have_display_names(declaration_context):
	from axc_agent_engine.plugins.general.integration.mcp.host import MCPTool

	plugin = BUILTIN_PLUGINS["mcp"]()
	plugin.initialize({"capability": "remote_access"}, declaration_context)
	try:
		definition = plugin._to_tool_definition("server", MCPTool(name="remote"))
		assert definition.display_name == "MCP 工具：remote"
		assert definition.capability == "remote_access"
		registry = ToolRegistry()
		registry.register_late(definition, plugin_name="mcp", reason="test discovery")
		assert registry.get("mcp.server.remote") is definition
	finally:
		await plugin.close()


def test_tool_declaration_requires_explicit_model_description():
	with pytest.raises(TypeError, match="required keyword-only argument: 'description'"):
		ToolDeclaration("sample", "示例")


@pytest.mark.parametrize("description", ["", " ", None, 123])
def test_loader_rejects_invalid_model_description(description, plugin_ctx):
	plugin_cls = metadata_plugin("invalid_description")
	declaration = ToolDeclaration("sample", "示例", description="Return a sample.")
	plugin_cls.tool_declarations = (declaration,)
	registry = PluginRegistry()
	registry.register_plugin(plugin_cls)
	object.__setattr__(declaration, "description", description)
	with pytest.raises(PluginInitError, match="Declaration description must be a non-empty string"):
		load_plugins({plugin_cls.name: {"enabled": True}}, plugin_ctx, registry)


@pytest.mark.parametrize("description", ["", " ", None, 123])
def test_tool_declaration_rejects_invalid_model_description(description):
	with pytest.raises(PluginInitError, match="Declaration description must be a non-empty string"):
		ToolDeclaration("sample", "示例", description=description)


from axc_agent_engine.extensions.errors import NotFoundError

from tests.knowledge import EmptyKnowledgeIndex

"""Host-facing static metadata contracts. 面向宿主的静态声明契约。"""

from dataclasses import FrozenInstanceError, asdict, replace
from unittest.mock import Mock

import pytest

from axc_agent_engine.bundles.builtin import BUILTIN_PLUGINS
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.errors import ConfigError, PluginInitError
from axc_agent_engine.extensions.resources import ResourceRegistry
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.strategy import StrategyRuntime
from axc_agent_engine.extensions.tool import tool
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.host import (
	CapabilityDeclaration,
	ConfigAvailability,
	LocalPythonProgramExecutor,
	PluginDeclaration,
	ResourceAvailability,
	ToolDeclaration,
	UndeclaredResourceError,
)
from axc_agent_engine.plugins.general.context.graph.host import InMemoryGraphStore
from axc_agent_engine.plugins.general.coordination.sessions.host import SessionService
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
			"sessions.service": Mock(spec=SessionService),
		}
	)
	return plugin_ctx


def sample_tool(**changes):
	fields = {
		"description": "Return execution statistics.",
		"parameters": {"type": "object", "properties": {}},
		"invocation": "agent",
		"availability": None,
	}
	fields.update(changes)
	return ToolDeclaration("tool", "工具", "Tool", **fields)


def assert_tool_declarations(plugin, declaration):
	declared = {item.name: item for item in declaration.tools}
	capabilities = {item.name for item in declaration.capabilities}
	registry = ToolRegistry()
	for actual in plugin.get_tools():
		assert actual.name in declared
		expected = declared[actual.name]
		assert actual.declaration == expected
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
	assert hasattr(plugin_cls, "tool_declarations")
	assert hasattr(plugin_cls, "capability_declarations")
	assert declaration.depends_on == tuple(plugin_cls.depends_on)
	plugin = plugin_cls()
	try:
		plugin.initialize({}, declaration_context)
		if name in ("collaboration", "swarm"):
			declaration = replace(declaration, tools=plugin.get_tool_declarations())
		assert_tool_declarations(plugin, declaration)
	finally:
		await plugin.close()


@pytest.mark.parametrize("mode", ["codeact", "ptc"])
def test_strategy_program_tools_are_not_static_declarations(mode):
	plugin = BUILTIN_PLUGINS[mode]
	settings = {field.key: field.default for field in plugin.config_schema.fields}
	execution = ProgramExecution(Mock(spec=StrategyRuntime), LocalPythonProgramExecutor(), mode, settings)
	assert plugin.tool_declarations == ()
	assert execution.definition().name == ("run_code" if mode == "ptc" else "execute_code")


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
		declaration = registry.get_plugin_declaration(name, config)
		if name in ("collaboration", "swarm"):
			declaration = replace(declaration, tools=plugin.get_tool_declarations())
		assert_tool_declarations(plugin, declaration)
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
		assert set(registry.get_plugin_config_schema(name).model_dump()) == {"fields"}
	assert len(registry.list_plugin_config_schemas()) == len(BUILTIN_PLUGINS)


def metadata_plugin(name, dependencies=(), *, priority=50, phase="core"):
	return type(
		name,
		(BasePlugin,),
		{
			"manifest": behavior_manifest(name, name="测试插件", dependencies=dependencies),
			"category": "capability",
			"priority": priority,
			"phase": phase,
			"config_schema": config_schema([]),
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
	definition = declared_tool(name="invalid")
	object.__setattr__(definition.declaration, "display_name", label)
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
			{"tools": (sample_tool(capability="missing"),)},
			"undeclared capability",
		),
		(
			{"tools": (sample_tool(),) * 2},
			"duplicate tools",
		),
		({"capabilities": (CapabilityDeclaration("cap", "safe"),) * 2}, "duplicate capabilities"),
		(
			{"tools": [sample_tool()]},
			"tuple of ToolDeclaration",
		),
		({"capabilities": ("cap",)}, "tuple of CapabilityDeclaration"),
		({"dynamic_tools": "yes"}, "must be a boolean"),
		({"depends_on": (" ",)}, "non-empty string"),
	],
)
def test_invalid_plugin_declarations_fail(changes, match):
	valid = PluginDeclaration(
		"test",
		"测试",
		"Test",
		"测试插件",
		"Test plugin",
		(),
		(),
		(),
		"capability",
	)
	with pytest.raises(PluginInitError, match=match):
		replace(valid, **changes)


@pytest.mark.parametrize("risk", ["blocked", "", "unknown", None])
def test_invalid_declaration_risk_fails(risk):
	with pytest.raises(PluginInitError, match="risk_level"):
		CapabilityDeclaration("cap", risk)
	with pytest.raises(PluginInitError, match="risk_level"):
		sample_tool(risk_level=risk)


async def test_mcp_dynamic_tools_have_display_names(declaration_context):
	from axc_agent_engine.plugins.general.integration.mcp.host import MCPTool

	plugin = BUILTIN_PLUGINS["mcp"]()
	plugin.initialize({"capability": "remote_access"}, declaration_context)
	try:
		definition = plugin._to_tool_definition("server", MCPTool(name="remote", description="Remote tool"))
		assert definition.display_name == "MCP 工具：remote"
		assert definition.capability == "remote_access"
		assert definition.declaration.invocation == "agent"
		assert definition.declaration.parameters == {"type": "object", "properties": {}}
		registry = ToolRegistry()
		registry.register_late(definition, plugin_name="mcp", reason="test discovery")
		assert registry.get("mcp.server.remote") is definition
	finally:
		await plugin.close()


def test_tool_declaration_requires_explicit_model_description():
	with pytest.raises(TypeError, match="required keyword-only arguments"):
		ToolDeclaration("sample", "示例", "Sample")


def test_tool_declaration_requires_parameters_invocation_and_availability():
	with pytest.raises(TypeError, match="required keyword-only arguments"):
		ToolDeclaration("sample", "示例", "Sample", description="Return a sample.")


@pytest.mark.parametrize("description", ["", " ", None, 123])
def test_loader_rejects_invalid_model_description(description, plugin_ctx):
	plugin_cls = metadata_plugin("invalid_description")
	declaration = sample_tool()
	plugin_cls.tool_declarations = (declaration,)
	registry = PluginRegistry()
	registry.register_plugin(plugin_cls)
	object.__setattr__(declaration, "description", description)
	with pytest.raises(PluginInitError, match="Declaration description must be a non-empty string"):
		load_plugins({plugin_cls.name: {"enabled": True}}, plugin_ctx, registry)


@pytest.mark.parametrize("description", ["", " ", None, 123])
def test_tool_declaration_rejects_invalid_model_description(description):
	with pytest.raises(PluginInitError, match="Declaration description must be a non-empty string"):
		sample_tool(description=description)


def test_registry_returns_config_dependent_parameters_without_construction(monkeypatch):
	from axc_agent_engine.plugins.general.context.graph.plugin import GraphPlugin

	def forbidden(*args, **kwargs):
		raise AssertionError("Static discovery constructed a plugin")

	monkeypatch.setattr(GraphPlugin, "__init__", forbidden)
	registry = PluginRegistry()
	registry.register_plugin(GraphPlugin)
	declaration = registry.get_plugin_declaration("graph", {"default_limit": 7})
	search = next(item for item in declaration.tools if item.name == "graph_search")
	assert search.parameters["properties"]["limit"]["default"] == 7
	assert declaration.required_resources == ("graph.store",)
	assert declaration.category == "resource"
	with pytest.raises(ConfigError, match="Unknown config field"):
		registry.get_plugin_declaration("graph", {"unknown": 1})


def test_registration_rejects_unknown_availability_config_key():
	plugin_cls = metadata_plugin("bad_availability")
	plugin_cls.tool_declarations = (sample_tool(availability=ConfigAvailability("missing", True)),)
	with pytest.raises(PluginInitError, match="unknown config key"):
		PluginRegistry().register_plugin(plugin_cls)


def test_registration_rejects_undeclared_availability_resource():
	plugin_cls = metadata_plugin("bad_resource_availability")
	plugin_cls.tool_declarations = (sample_tool(availability=ResourceAvailability("missing.resource")),)
	with pytest.raises(PluginInitError, match="undeclared resource"):
		PluginRegistry().register_plugin(plugin_cls)


def test_plugin_cannot_read_an_undeclared_resource(plugin_ctx):
	class UndeclaredPlugin(BasePlugin):
		category = "capability"
		manifest = behavior_manifest("undeclared_resource")
		config_schema = config_schema([])

		def initialize(self, config, ctx):
			ctx.resources.require("host.secret")

	registry = PluginRegistry()
	registry.register_plugin(UndeclaredPlugin)
	with pytest.raises(PluginInitError, match="was not declared") as caught:
		load_plugins({UndeclaredPlugin.name: {"enabled": True}}, plugin_ctx, registry)
	assert isinstance(caught.value.__cause__, UndeclaredResourceError)


def test_plugin_tools_must_carry_matching_declarations(plugin_ctx):
	class MismatchedPlugin(BasePlugin):
		category = "capability"
		manifest = behavior_manifest("mismatched_tool")
		config_schema = config_schema([])
		tool_declarations = (sample_tool(),)

		def get_tools(self):
			return [declared_tool(name="tool", display_name="工具", description="Return execution statistics.")]

	plugin = MismatchedPlugin()
	plugin.initialize({}, plugin_ctx)
	with pytest.raises(PluginInitError, match="does not match"):
		plugin.validate_tools(plugin.get_tools())

	declaration = sample_tool()
	tool = ToolDefinition.from_declaration(declaration, ToolExecution())
	object.__setattr__(tool.declaration, "description", "Changed after declaration")
	MismatchedPlugin.tool_declarations = (declaration,)
	with pytest.raises(PluginInitError, match="does not match"):
		plugin.validate_tools([tool])


from axc_agent_engine.extensions.errors import NotFoundError
from tests.tooling import declared_tool

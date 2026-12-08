"""Tests for plugin config_schema declarations.
中文：插件 config_schema 声明测试。"""

from __future__ import annotations

import pytest

from axc_agent_engine.bundles.builtin import BUILTIN_PLUGINS
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema, validate_plugin_config
from axc_agent_engine.extensions.errors import PluginInitError
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.plugins.general.context.compress.plugin import CompressPlugin
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
from tests.host import host_engine
from tests.manifests import behavior_manifest


class SchemaOnlyPlugin(BasePlugin):
	category = "capability"
	manifest = behavior_manifest("schema_only", name="Schema 测试")
	config_schema = config_schema([])

	def initialize(self, config: dict, plugin_ctx) -> None:
		super().initialize(config, plugin_ctx)
		self.config = config


def test_all_available_builtin_plugins_declare_config_schema():
	registry = PluginRegistry()
	registry.register_plugins(BUILTIN_PLUGINS.values())
	assert set(registry.list_plugin_config_schemas()) == set(BUILTIN_PLUGINS)


def test_schema_contains_only_configuration_fields() -> None:
	schema = config_schema([])
	assert set(schema.model_dump()) == {"fields"}


def test_schema_query_contains_common_fields():
	registry = PluginRegistry()
	registry.register_plugin(CompressPlugin)
	schema = registry.get_plugin_config_schema("compress")
	fields = {field.key: field for field in schema.fields}
	assert fields["enabled"].label == "启用"
	assert fields["enabled"].default is False
	assert "required" not in fields


def test_compress_schema_has_nested_summary_and_windows():
	registry = PluginRegistry()
	registry.register_plugin(CompressPlugin)
	schema = registry.get_plugin_config_schema("compress")
	fields = {field.key: field for field in schema.fields}
	summary = {field.key: field for field in fields["summary"].children}
	context_window = {field.key: field for field in fields["context_window"].children}
	recent_window = {field.key: field for field in fields["recent_window"].children}
	assert summary["after_rounds"].default == 8
	assert summary["max_tokens"].default == 800
	assert context_window["max_input_tokens"].default == 24000
	assert recent_window["rounds"].default == 4


def test_mcp_schema_has_servers_array_object_fields():
	registry = PluginRegistry()
	registry.register_plugin(BUILTIN_PLUGINS["mcp"])
	schema = registry.get_plugin_config_schema("mcp")
	fields = {field.key: field for field in schema.fields}
	servers = fields["servers"]
	assert servers.type == "array"
	assert servers.item_schema is not None
	server_fields = {field.key: field for field in servers.item_schema.children}
	assert server_fields["command"].type == "string"
	assert "required" not in server_fields
	assert server_fields["url"].default is None


async def test_agent_template_instantiate_rejects_extra_unknown_plugin_key(mock_llm, tmp_path):
	registry = PluginRegistry()
	registry.register_plugin(SchemaOnlyPlugin)
	path = tmp_path / "agent.yaml"
	path.write_text(
		"""
name: schema_agent
plugins:
  schema_only:
    enabled: true
    unknown_key: still_allowed
""",
		encoding="utf-8",
	)
	engine = host_engine(plugin_registry=registry)
	with pytest.raises(PluginInitError, match="Unknown config field"):
		await engine.load_agent_template(str(path)).instantiate(models=AgentModels(default=mock_llm))


def test_validate_plugin_config_rejects_boundary_errors():
	schema = config_schema(
		[
			PluginConfigField(
				key="mode", label="Mode", type="string", description="Mode.", enum=["a", "b"], required=True
			),
			PluginConfigField(key="count", label="Count", type="integer", description="Count."),
			PluginConfigField(key="ratio", label="Ratio", type="number", description="Ratio."),
			PluginConfigField(key="flag", label="Flag", type="boolean", description="Flag."),
			PluginConfigField(
				key="nested",
				label="Nested",
				description="Nested object.",
				children=[PluginConfigField(key="name", label="Name", type="string", description="Name.")],
				type="object",
				default={},
			),
			PluginConfigField(
				key="items",
				label="Items",
				description="String items.",
				item_schema=PluginConfigField(key="", label="Item", type="string", description="Item."),
				type="array",
				default=[],
			),
			PluginConfigField(key="free", label="Free", type="object", description="Free object."),
		],
	)
	validate_plugin_config(
		"strict",
		{
			"mode": "a",
			"count": 1,
			"ratio": 1.5,
			"flag": False,
			"nested": {"name": "ok"},
			"items": ["x"],
			"free": {"any": {"shape": True}},
		},
		schema,
	)
	cases = [
		({"mode": "a", "unknown": 1}, "Unknown config field"),
		({"count": 1}, "Missing required"),
		({"mode": "z"}, "must be one of"),
		({"mode": "a", "count": True}, "integer"),
		({"mode": "a", "ratio": True}, "number"),
		({"mode": "a", "flag": "yes"}, "boolean"),
		({"mode": "a", "nested": []}, "object"),
		({"mode": "a", "nested": {"bad": "x"}}, "Unknown config field"),
		({"mode": "a", "items": "x"}, "array"),
		({"mode": "a", "items": [1]}, "string"),
	]
	for config, pattern in cases:
		with pytest.raises(ValueError, match=pattern):
			validate_plugin_config("strict", config, schema)


def test_validate_plugin_config_required_none_is_invalid():
	schema = config_schema(
		[
			PluginConfigField(key="name", label="Name", type="string", description="Name.", required=True),
		],
	)
	with pytest.raises(ValueError, match="required"):
		validate_plugin_config("strict", {"name": None}, schema)


@pytest.mark.parametrize("bad", ["read,write", "", {}, [None], ["read", 7], None])
def test_host_array_requires_an_actual_array_of_strings(bad):
	schema = config_schema(
		[
			PluginConfigField(
				key="tools",
				label="Tools",
				description="",
				item_schema=PluginConfigField(key="", label="Tool name", type="string", description=""),
				type="array",
				default=[],
			),
		],
	)
	with pytest.raises(ValueError, match="array|string"):
		validate_plugin_config("example", {"tools": bad}, schema)


def test_schema_declaration_does_not_split_scalar_enum():
	with pytest.raises(ValueError, match="list"):
		PluginConfigField(key="mode", label="Mode", type="string", description="", enum="ab")

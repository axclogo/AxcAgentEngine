"""Tests for explicit PluginRegistry behavior."""

from __future__ import annotations

from pathlib import Path

import pytest

from axc_agent_engine.bundles import builtin
from axc_agent_engine.bundles.builtin import BUILTIN_PLUGINS
from axc_agent_engine.extensions import PluginContext
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.errors import PluginInitError
from axc_agent_engine.plugins.general.governance.safety.plugin import SafetyPlugin
from axc_agent_engine.plugins.runtime.agent_runtime.loader import load_plugins
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
from tests.manifests import behavior_manifest
from tests.plugin_inventory import discover_plugins


def test_registry_starts_empty():
	registry = PluginRegistry()
	assert registry.list_plugin_ids() == []


def test_available_builtin_plugins_are_not_registered_automatically():
	registry = PluginRegistry()
	assert "safety" in BUILTIN_PLUGINS
	assert "safety" not in registry


def test_load_plugins_uses_only_explicit_registry():
	registry = PluginRegistry()
	with pytest.raises(NotFoundError, match="not registered"):
		load_plugins({"safety": {"enabled": True}}, PluginContext(), registry)
	registry.register_plugin(SafetyPlugin)
	plugins = load_plugins({"safety": {"enabled": True}}, PluginContext(), registry)
	assert [plugin.name for plugin in plugins] == ["safety"]


def test_register_many():
	registry = PluginRegistry()
	registry.register_plugins([SafetyPlugin])
	assert registry.list_plugin_ids() == ["safety"]


def test_register_requires_base_plugin_subclass():
	class StructuralPlugin:
		name = "structural"

		def initialize(self, config, plugin_ctx):
			pass

		def get_tools(self):
			return []

	registry = PluginRegistry()
	with pytest.raises(PluginInitError, match="must inherit BasePlugin"):
		registry.register_plugin(StructuralPlugin)


def test_register_requires_category():
	class MissingCategoryPlugin(BasePlugin):
		manifest = behavior_manifest("missing_category")
		config_schema = config_schema([])

	with pytest.raises(PluginInitError, match="category"):
		PluginRegistry().register_plugin(MissingCategoryPlugin)


def test_register_requires_config_schema():
	class MissingSchemaPlugin(BasePlugin):
		category = "capability"
		manifest = behavior_manifest("missing_schema")

	registry = PluginRegistry()
	with pytest.raises(PluginInitError, match="must declare config_schema"):
		registry.register_plugin(MissingSchemaPlugin)


def test_registered_factory_must_return_base_plugin():
	registry = PluginRegistry()
	with pytest.raises(PluginInitError, match="must inherit BasePlugin"):
		registry.register_factory("bad", lambda: object())


def test_registered_factory_must_return_matching_plugin_name():
	class CustomPlugin(BasePlugin):
		category = "capability"
		manifest = behavior_manifest("actual")
		config_schema = config_schema([])

	registry = PluginRegistry()
	with pytest.raises(PluginInitError, match="Plugin name mismatch"):
		registry.register_factory("configured", CustomPlugin)


def test_list_plugin_config_schemas_adds_common_fields():
	registry = PluginRegistry()
	registry.register_plugin(SafetyPlugin)
	schemas = registry.list_plugin_config_schemas()
	field_names = [field.key for field in schemas["safety"].fields]
	assert field_names[0] == "enabled"
	assert "required" not in field_names
	assert schemas["safety"].fields[0].default is False


def test_get_plugin_config_schema_returns_builtin_schema():
	registry = PluginRegistry()
	registry.register_plugin(SafetyPlugin)
	schema = registry.get_plugin_config_schema("safety")
	assert set(schema.model_dump()) == {"fields"}
	assert any(field.key == "prompt_injection" for field in schema.fields)


def test_builtin_catalog_is_an_explicit_selection_with_public_exports():
	builtin_dir = Path(builtin.__file__).parents[1] / "plugins"
	packages = {package.entries[0].package_id: package for package in discover_plugins(builtin_dir)}
	selected = {
		"react",
		"por",
		"eo",
		"codeact",
		"ptc",
		"builtin_tools",
		"collaboration",
		"compress",
		"cost_statistics",
		"graph",
		"hooks",
		"human_in_the_loop",
		"knowledge",
		"mcp",
		"memory",
		"output_format",
		"post_process",
		"reflexion",
		"repetition_guard",
		"risk_guard",
		"safety",
		"sessions",
		"skill",
		"swarm",
		"tracing",
		"webfetch",
	}
	assert set(BUILTIN_PLUGINS) == selected
	assert selected <= packages.keys()
	for name, plugin in BUILTIN_PLUGINS.items():
		assert plugin.name == name
		assert plugin.manifest in packages[name].entries
		assert plugin.__name__ in builtin.__all__
		assert getattr(builtin, plugin.__name__) is plugin


from axc_agent_engine.extensions.errors import NotFoundError

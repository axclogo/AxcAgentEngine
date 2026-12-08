"""Tests for #2 Plugin dependency declaration."""

import pytest

from axc_agent_engine.extensions import PluginContext
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.errors import PluginInitError
from axc_agent_engine.plugins.runtime.agent_runtime.loader import _validate_dependencies, load_plugins
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
from tests.manifests import behavior_manifest


class TestPluginDependsOn:
	def test_base_plugin_has_depends_on(self):
		class DefaultPlugin(BasePlugin):
			category = "capability"
			manifest = behavior_manifest("defaults")

		p = DefaultPlugin()
		assert p.depends_on == ()

	def test_custom_plugin_with_dependency(self):
		class PluginA(BasePlugin):
			category = "capability"
			manifest = behavior_manifest("plugin_a", dependencies=["plugin_b"])

		a = PluginA()
		assert a.depends_on == ("plugin_b",)

	def test_validate_dependencies_reorders(self):
		class PluginA(BasePlugin):
			category = "capability"
			manifest = behavior_manifest("a", dependencies=["b"])
			priority = 10

		class PluginB(BasePlugin):
			category = "capability"
			manifest = behavior_manifest("b")
			priority = 20

		plugins = [PluginA(), PluginB()]
		_validate_dependencies(plugins)
		names = [p.name for p in plugins]
		assert names.index("b") < names.index("a")

	def test_validate_dependencies_no_deps_unchanged(self):
		class PluginA(BasePlugin):
			category = "capability"
			manifest = behavior_manifest("a")
			priority = 10

		class PluginB(BasePlugin):
			category = "capability"
			manifest = behavior_manifest("b")
			priority = 20

		plugins = [PluginA(), PluginB()]
		_validate_dependencies(plugins)
		assert plugins[0].name == "a"
		assert plugins[1].name == "b"

	def test_validate_dependencies_missing_dep_raises(self):
		class PluginA(BasePlugin):
			category = "capability"
			manifest = behavior_manifest("a", dependencies=["nonexistent"])

		plugins = [PluginA()]
		with pytest.raises(PluginInitError, match="depends on nonexistent"):
			_validate_dependencies(plugins)

	def test_validate_dependencies_already_correct_order(self):
		class PluginA(BasePlugin):
			category = "capability"
			manifest = behavior_manifest("a", dependencies=["b"])
			priority = 20

		class PluginB(BasePlugin):
			category = "capability"
			manifest = behavior_manifest("b")
			priority = 10

		plugins = [PluginB(), PluginA()]
		_validate_dependencies(plugins)
		assert plugins[0].name == "b"
		assert plugins[1].name == "a"

	def test_load_plugins_validates_deps(self):
		"""Integration: load_plugins calls dependency validation."""
		ctx = PluginContext()
		# Empty config should work fine
		result = load_plugins({}, ctx, PluginRegistry())
		assert result == []

	def test_load_plugins_enabled_not_found(self):
		ctx = PluginContext()
		with pytest.raises(NotFoundError):
			load_plugins({"nonexistent": {"enabled": True}}, ctx, PluginRegistry())


from axc_agent_engine.extensions.errors import NotFoundError

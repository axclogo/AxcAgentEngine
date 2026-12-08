"""Manifest identity and typed-interface registration boundaries. 清单身份与类型接口注册边界。"""

from dataclasses import replace

import pytest

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.errors import PluginInitError
from axc_agent_engine.kernel import ServiceKey
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
from tests.manifests import behavior_manifest


def plugin_class(identifier="example", *, requires=()):
	class Example(BasePlugin):
		category = "capability"
		manifest = behavior_manifest(identifier, name="Example display", requires=requires)
		services = requires
		config_schema = config_schema([])

	return Example


@pytest.mark.parametrize("candidate", [None, object(), 42, "plugin", BasePlugin()])
def test_registration_requires_a_real_plugin_class(candidate):
	registry = PluginRegistry()
	with pytest.raises(PluginInitError, match="inherit BasePlugin"):
		registry.register_plugin(candidate)
	with pytest.raises(PluginInitError, match="inherit BasePlugin"):
		registry.register_factory("example", lambda: None, plugin_cls=candidate)
	assert registry.list_plugin_ids() == []


def test_missing_manifest_is_rejected_without_constructing_plugin():
	class Missing(BasePlugin):
		category = "capability"

		def __init__(self):
			raise AssertionError("Registration must not construct plugins")

	with pytest.raises(PluginInitError, match="behavior manifest"):
		PluginRegistry().register_plugin(Missing)


@pytest.mark.parametrize("metadata", [None, {}, "manifest.json"])
def test_unparsed_manifest_is_rejected(metadata):
	plugin = plugin_class()
	plugin.manifest = metadata
	with pytest.raises(PluginInitError, match="behavior manifest"):
		PluginRegistry().register_plugin(plugin)


def test_runtime_entry_cannot_register_as_behavior():
	plugin = plugin_class()
	plugin.manifest = replace(plugin.manifest, entrypoint="runtime")
	with pytest.raises(PluginInitError, match="behavior manifest"):
		PluginRegistry().register_plugin(plugin)


@pytest.mark.parametrize(
	"field",
	[
		"name",
		"display_name",
		"display_name_en",
		"description",
		"description_en",
		"version",
		"depends_on",
		"required_services",
	],
)
def test_duplicate_metadata_is_rejected_at_class_definition(field):
	with pytest.raises(TypeError, match="duplicate fields"):
		type("Duplicate", (BasePlugin,), {"manifest": behavior_manifest("duplicate"), field: "override"})


@pytest.mark.parametrize(
	"field", ["name", "display_name", "display_name_en", "description", "description_en", "version", "depends_on"]
)
def test_instance_metadata_views_are_read_only(field):
	plugin = plugin_class()()
	with pytest.raises(AttributeError, match="immutable manifest"):
		setattr(plugin, field, "override")


@pytest.mark.parametrize("bindings", [(), [ServiceKey("records")], (ServiceKey("unknown"),), (object(),)])
def test_interface_bindings_must_exactly_match_manifest(bindings):
	plugin = plugin_class(requires=(ServiceKey("records"),))
	plugin.services = bindings
	with pytest.raises(PluginInitError, match="interfaces are invalid"):
		PluginRegistry().register_plugin(plugin)


def test_duplicate_interface_bindings_rejected():
	key = ServiceKey("records")
	plugin = plugin_class(requires=(key,))
	plugin.services = (key, key)
	with pytest.raises(PluginInitError, match="Duplicate interface"):
		PluginRegistry().register_plugin(plugin)


def test_discovery_exposes_same_immutable_manifest_without_factory_calls():
	plugin, calls = plugin_class(), []
	registry = PluginRegistry()

	def factory():
		calls.append(True)
		return plugin()

	registry.register_factory("example", factory, plugin_cls=plugin)
	assert registry.get_plugin_manifest("example") is plugin.manifest
	assert registry.get_plugin_declaration("example").display_name == plugin.manifest.name
	assert calls == []
	instance = registry.create_plugin("example")
	assert instance.manifest is plugin.manifest
	assert calls == [True]
	with pytest.raises(NotFoundError, match="not registered"):
		registry.get_plugin_manifest("missing")


def test_factory_cannot_swap_manifest_after_registration():
	plugin = plugin_class()
	registry = PluginRegistry()

	def factory():
		instance = plugin()
		instance.manifest = replace(plugin.manifest, description="Changed manifest")
		return instance

	registry.register_factory("example", factory, plugin_cls=plugin)
	with pytest.raises(PluginInitError, match="different manifest"):
		registry.create_plugin("example")


def test_non_callable_factory_rejected_at_registration():
	with pytest.raises(PluginInitError, match="callable"):
		PluginRegistry().register_factory("example", None, plugin_cls=plugin_class())


@pytest.mark.parametrize("change", ["entrypoint", "services", "missing"])
async def test_direct_instances_cannot_bypass_registry_manifest_contract(change):
	from axc_agent_engine.kernel import Scope
	from axc_agent_engine.plugins.runtime.agent_runtime.loader import adopt_plugins

	plugin = plugin_class()
	instance = plugin()
	if change == "entrypoint":
		plugin.manifest = replace(plugin.manifest, entrypoint="runtime")

	elif change == "services":
		plugin.services = (ServiceKey("unknown"),)
	else:
		del plugin.manifest
	scope = Scope()
	with pytest.raises(PluginInitError):
		adopt_plugins([instance], scope)
	await scope.close()


async def test_direct_adoption_rejects_service_providers_before_ownership_transfer():
	from axc_agent_engine.kernel import Scope
	from axc_agent_engine.plugins.runtime.agent_runtime.loader import adopt_plugins

	plugin = plugin_class()
	plugin.manifest = replace(plugin.manifest, provides=("records",))
	plugin.services = (ServiceKey("records"),)
	scope = Scope()
	with pytest.raises(PluginInitError, match="require initialization through the registry"):
		adopt_plugins([plugin()], scope)
	await scope.close()


async def test_registry_initialization_publishes_behavior_service_and_owned_adoption_preserves_it():
	from axc_agent_engine.extensions.context import PluginContext
	from axc_agent_engine.kernel import Kernel
	from axc_agent_engine.plugins.runtime.agent_runtime.loader import adopt_plugins, initialized_plugins

	key = ServiceKey[int]("records", int)
	provider, consumer = plugin_class("provider"), plugin_class("consumer", requires=(key,))
	provider.manifest = replace(provider.manifest, provides=(key.name,))
	provider.services = (key,)
	observed = []

	def publish(self, config, ctx):
		ctx.capabilities.provide(key, 42)

	def consume(self, config, ctx):
		observed.append(ctx.capabilities.require(key))

	provider.initialize, consumer.initialize = publish, consume
	registry = PluginRegistry()
	registry.register_plugins([provider, consumer])
	kernel = Kernel()
	with initialized_plugins(
		{"consumer": {"enabled": True}, "provider": {"enabled": True}},
		PluginContext(capabilities=kernel.scope),
		registry,
		set(),
	) as active:
		assert observed == [42]
		assert adopt_plugins(active, kernel.scope) is active
	await kernel.close()
	assert active == []


async def test_owned_collection_cannot_move_to_another_scope_or_leak_replacement_release():
	from axc_agent_engine.kernel import Scope
	from axc_agent_engine.plugins.runtime.agent_runtime.loader import adopt_plugins

	first, second = Scope(), Scope()
	released = []

	def original_release():
		released.append("original")

	def rejected_release():
		released.append("rejected")

	owned = adopt_plugins([plugin_class()()], first, original_release)
	assert adopt_plugins(owned, first, original_release) is owned
	with pytest.raises(ValueError, match="another scope"):
		adopt_plugins(owned, second)
	with pytest.raises(ValueError, match="another scope"):
		adopt_plugins(owned, second, original_release)
	with pytest.raises(ValueError, match="resource owner"):
		adopt_plugins(owned, second, rejected_release)
	await second.close()
	assert released == ["rejected"]
	assert len(owned) == 1
	await first.close()
	assert released == ["rejected", "original"]
	assert owned == []


async def test_successful_initialization_inside_caught_exception_does_not_trigger_rollback():
	from axc_agent_engine.extensions.context import PluginContext
	from axc_agent_engine.kernel import Scope
	from axc_agent_engine.plugins.runtime.agent_runtime.loader import initialized_plugins

	registry = PluginRegistry()
	registry.register_plugin(plugin_class())
	scope, pending = Scope(), set()
	try:
		raise ValueError("already handled by caller")
	except ValueError:
		with initialized_plugins({"example": {"enabled": True}}, PluginContext(capabilities=scope), registry, pending):
			pass
	assert pending == set()
	await scope.close()


from axc_agent_engine.extensions.errors import NotFoundError

"""Strict metadata and graph declarations share one parser. 严格元数据与依赖声明共用同一解析器。"""

import json
from dataclasses import replace

import pytest

from axc_agent_engine.kernel import (
	Kernel,
	ManifestError,
	Plugin,
	ServiceKey,
	load_manifest,
	parse_manifest,
	resolve_interfaces,
)
from tests.kernel.helpers import make_plugin


def document():
	return {
		"schema_version": 1,
		"id": "example",
		"name": "示例插件",
		"name_en": "Example plugin",
		"description": "提供显式声明的示例接口。",
		"description_en": "Provides an explicitly declared example interface.",
		"version": "1.2.3",
		"entrypoints": {
			"runtime": {"id": "example.runtime", "dependencies": [], "provides": ["example.value"], "requires": []}
		},
	}


@pytest.mark.parametrize(
	"field", ["schema_version", "id", "name", "name_en", "description", "description_en", "version", "entrypoints"]
)
def test_every_package_field_is_required(field):
	value = document()
	del value[field]
	with pytest.raises(ManifestError, match="missing"):
		parse_manifest(value, "runtime")


@pytest.mark.parametrize("field", ["id", "dependencies", "provides", "requires"])
def test_every_entrypoint_field_is_required(field):
	value = document()
	del value["entrypoints"]["runtime"][field]
	with pytest.raises(ManifestError, match="missing"):
		parse_manifest(value, "runtime")


@pytest.mark.parametrize("entry", [False, True])
def test_unknown_fields_are_rejected_including_executable_entrypoints(entry):
	value = document()
	target = value["entrypoints"]["runtime"] if entry else value
	target["import"] = "os.system"
	with pytest.raises(ManifestError, match="unknown"):
		parse_manifest(value, "runtime")


@pytest.mark.parametrize("field", ["id", "name", "name_en", "description", "description_en", "version"])
@pytest.mark.parametrize("invalid", ["", "  ", True, None, 3, [], {}])
def test_required_text_has_no_implicit_defaults(field, invalid):
	value = document()
	value[field] = invalid
	with pytest.raises(ManifestError):
		parse_manifest(value, "runtime")


@pytest.mark.parametrize("version", [True, False, "1", 1.0, 0, 2, -1, None])
def test_only_integer_schema_version_one_is_supported(version):
	value = document()
	value["schema_version"] = version
	with pytest.raises(ManifestError, match="schema_version"):
		parse_manifest(value, "runtime")


@pytest.mark.parametrize("version", ["01.0.0", "1.0", "1.2.3-beta", "v1.2.3", "1.2.-3"])
def test_plugin_version_is_an_explicit_numeric_triple(version):
	value = document()
	value["version"] = version
	with pytest.raises(ManifestError, match="version"):
		parse_manifest(value, "runtime")


@pytest.mark.parametrize("field", ["dependencies", "provides", "requires"])
@pytest.mark.parametrize("invalid", [True, None, "one", {}, [True], [""], ["same", "same"]])
def test_interface_and_dependency_arrays_are_typed_and_unique(field, invalid):
	value = document()
	value["entrypoints"]["runtime"][field] = invalid
	with pytest.raises(ManifestError):
		parse_manifest(value, "runtime")


@pytest.mark.parametrize("invalid", [None, [], True, {}, {"runtime": None}, {"bad label": {}}])
def test_entrypoint_container_and_all_entries_are_validated(invalid):
	value = document()
	value["entrypoints"] = invalid
	with pytest.raises(ManifestError):
		parse_manifest(value, "runtime")


def test_all_entrypoints_are_checked_even_when_selecting_a_valid_one():
	value = document()
	value["entrypoints"]["behavior"] = {
		"id": "other",
		"dependencies": [],
		"provides": [],
		"requires": [],
		"code": "unsafe",
	}
	with pytest.raises(ManifestError, match="unknown"):
		parse_manifest(value, "runtime")


def test_multi_entrypoint_selection_keeps_common_identity_and_distinct_contracts(tmp_path):
	value = document()
	value["entrypoints"]["behavior"] = {
		"id": "example.behavior",
		"dependencies": ["other.behavior"],
		"provides": [],
		"requires": ["example.value"],
	}
	path = tmp_path / "manifest.json"
	path.write_text(json.dumps(value), encoding="utf-8")
	runtime = load_manifest(path, "runtime")
	behavior = parse_manifest(json.dumps(value), "behavior")
	assert runtime.package_id == behavior.package_id == "example"
	assert runtime.id == "example.runtime" and behavior.id == "example.behavior"
	assert behavior.dependencies == ("other.behavior",)
	assert runtime.provides == behavior.requires == ("example.value",)
	assert runtime.description == behavior.description == value["description"]
	with pytest.raises(ManifestError, match="no entrypoint"):
		load_manifest(path, "missing")


@pytest.mark.parametrize("key", ["schema_version", "description", "id"])
def test_duplicate_json_keys_are_rejected_at_every_level(key):
	text = json.dumps(document())
	needle = json.dumps(key) + ":"
	position = text.index(needle)
	text = text[:position] + json.dumps(key) + ": null, " + text[position:]
	with pytest.raises(ManifestError, match="Duplicate JSON key"):
		parse_manifest(text, "runtime")


def test_duplicate_nested_json_keys_and_invalid_json_are_rejected():
	text = json.dumps(document()).replace('"provides":', '"provides": [], "provides":')
	with pytest.raises(ManifestError, match="Duplicate JSON key"):
		parse_manifest(text, "runtime")
	with pytest.raises(ManifestError, match="Invalid manifest JSON"):
		parse_manifest("{", "runtime")
	with pytest.raises(ManifestError, match="must be an object"):
		parse_manifest("[]", "runtime")


@pytest.mark.parametrize("case", ["duplicate_entry", "self_dependency", "overlap", "invalid_id"])
def test_conflicting_identity_and_interface_declarations_fail(case):
	value = document()
	entry = value["entrypoints"]["runtime"]
	if case == "duplicate_entry":
		value["entrypoints"]["behavior"] = dict(entry)
	elif case == "self_dependency":
		entry["dependencies"] = [entry["id"]]
	elif case == "overlap":
		entry["requires"] = list(entry["provides"])
	else:
		entry["id"] = "../unsafe"
	with pytest.raises(ManifestError):
		parse_manifest(value, "runtime")


def test_selected_manifest_cannot_be_mutably_or_invalidly_reconstructed():
	manifest = parse_manifest(document(), "runtime")
	with pytest.raises(ManifestError, match="immutable"):
		replace(manifest, provides=["example.value"])
	with pytest.raises(ManifestError):
		replace(manifest, package_id=" ")
	with pytest.raises(ManifestError):
		parse_manifest(document(), True)


def test_typed_binding_resolution_has_one_authoritative_interface_list():
	manifest = parse_manifest(document(), "runtime")
	value = ServiceKey("example.value", int)
	assert resolve_interfaces(manifest, (value,)) == ((value,), ())
	plugin = Plugin(manifest, lambda scope: scope.provide(value, 1), services=(value,))
	assert plugin.id == manifest.id and plugin.name == manifest.name
	assert plugin.provides == (value,) and plugin.requires == ()
	for invalid in ((), (ServiceKey("other"),), (value, value)):
		with pytest.raises(ValueError):
			resolve_interfaces(manifest, invalid)
	for invalid in ([value], ("example.value",)):
		with pytest.raises(TypeError):
			resolve_interfaces(manifest, invalid)
	with pytest.raises(TypeError, match="PluginManifest"):
		Plugin("legacy", lambda scope: None)
	with pytest.raises(TypeError, match="callable"):
		Plugin(manifest, None, services=(value,))


async def test_hard_plugin_dependencies_sort_and_prevent_early_unload():
	order = []
	kernel = Kernel()
	provider = make_plugin("provider", lambda scope: order.append("provider"))
	consumer = make_plugin("consumer", lambda scope: order.append("consumer"), dependencies=("provider",))
	await kernel.mount([consumer, provider])
	assert order == ["provider", "consumer"]
	with pytest.raises(ValueError, match="dependants"):
		await kernel.unmount("provider")
	await kernel.unmount("consumer")
	await kernel.unmount("provider")
	await kernel.close()


@pytest.mark.parametrize("cycle", [False, True])
async def test_hard_dependency_missing_or_cycle_fails_before_setup(cycle):
	order = []
	kernel = Kernel()
	plugins = [make_plugin("one", lambda scope: order.append(1), dependencies=("two",))]
	if cycle:
		plugins.append(make_plugin("two", lambda scope: order.append(2), dependencies=("one",)))
	with pytest.raises(ValueError):
		await kernel.mount(plugins)
	assert order == []
	await kernel.close()


async def test_entrypoint_id_conflicts_across_packages_are_rejected():
	first = make_plugin("same", lambda scope: None)
	second = Plugin(replace(first.manifest, package_id="another_package"), lambda scope: None)
	kernel = Kernel()
	with pytest.raises(ValueError, match="Duplicate plugin"):
		await kernel.mount([first, second])
	await kernel.close()


async def test_hard_dependencies_are_local_and_can_reference_already_active_plugins():
	kernel = Kernel()
	await kernel.mount([make_plugin("provider", lambda scope: None)])
	consumer = make_plugin("consumer", lambda scope: None, dependencies=("provider",))
	await kernel.mount([consumer])
	child = kernel.child()
	with pytest.raises(ValueError, match="Missing plugin dependencies"):
		await child.mount([consumer])
	await kernel.close()


async def test_closing_hard_dependency_rejects_new_consumers():
	kernel = Kernel()
	attempts = []

	def cleanup():
		attempts.append(1)
		if len(attempts) == 1:
			raise OSError("retry")

	await kernel.mount([make_plugin("provider", lambda scope: scope.defer(cleanup))])
	with pytest.raises(ExceptionGroup):
		await kernel.unmount("provider")
	with pytest.raises(RuntimeError, match="closing"):
		await kernel.mount([make_plugin("consumer", lambda scope: None, dependencies=("provider",))])
	await kernel.close()

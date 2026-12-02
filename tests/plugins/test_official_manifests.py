"""Official plugin packages expose complete registration metadata. 官方插件包提供完整注册元数据。"""

import importlib
from pathlib import Path

import pytest

import axc_agent_engine
from tests.plugin_inventory import discover_plugins

PLUGIN_ROOT = Path(axc_agent_engine.__file__).resolve().parent / "plugins"
PACKAGES = discover_plugins(PLUGIN_ROOT)
BY_ID = {package.entries[0].package_id: package for package in PACKAGES}


@pytest.mark.parametrize("package", PACKAGES, ids=lambda package: package.entries[0].package_id)
def test_official_package_manifest_is_valid_and_documented(package):
	assert package.entries
	for name in ("README.md", "README.zh-CN.md"):
		assert "[manifest.json](manifest.json)" in (package.root / name).read_text()


@pytest.mark.parametrize("name", ["react", "risk_guard"])
def test_mixed_package_keeps_behavior_and_service_dependencies_separate(name):
	entries = {entry.entrypoint: entry for entry in BY_ID[name].entries}
	assert set(entries) == {"behavior", "runtime"}
	assert entries["behavior"].provides == ()
	assert entries["runtime"].provides


@pytest.mark.parametrize("name", ["memory", "compress", "reflexion", "output_format", "knowledge", "por"])
def test_auxiliary_model_consumers_declare_real_service_dependency(name):
	entry = next(entry for entry in BY_ID[name].entries if entry.entrypoint == "behavior")
	assert "runtime.auxiliary_model" in entry.requires


@pytest.mark.parametrize(
	"name,module",
	[
		("agent_runtime", "plugin"),
		("model_runtime", "plugin"),
		("session_runtime", "plugin"),
		("tool_runtime", "plugin"),
		("workflow_runtime", "plugin"),
		("react", "service"),
		("risk_guard", "service"),
	],
)
def test_runtime_provider_uses_exact_manifest_service_names(name, module):
	package = BY_ID[name]
	provider = importlib.import_module(f"{package.module}.{module}").plugin
	entry = next(entry for entry in package.entries if entry.entrypoint == "runtime")
	assert {key.name for key in provider.provides} == set(entry.provides)
	assert {key.name for key in provider.requires} == set(entry.requires)


def test_task_runtime_factory_reads_its_manifest():
	from axc_agent_engine.adapters.storage.memory_tasks import InMemoryTaskStore
	from axc_agent_engine.adapters.storage.task_artifacts import InMemoryTaskArtifactStore
	from axc_agent_engine.plugins.runtime.task_runtime.plugin import task_runtime_plugin
	from axc_agent_engine.plugins.runtime.task_runtime.resources import TaskResources
	from axc_agent_engine.plugins.runtime.task_runtime.verification import VerifierRegistry

	resources = TaskResources("manifest-test", InMemoryTaskStore(), InMemoryTaskArtifactStore(), VerifierRegistry())
	provider = task_runtime_plugin(resources)
	assert provider.manifest.package_id == "task_runtime"
	assert provider.manifest.entrypoint == "runtime"
	assert {key.name for key in provider.provides} == {"tasks.runtime"}
	assert {key.name for key in provider.requires} == {
		"runtime.agent_lookup",
		"runtime.react_loop_factory",
		"runtime.tool_policy",
	}


@pytest.mark.parametrize(
	"package",
	[package for package in PACKAGES if any(entry.entrypoint == "behavior" for entry in package.entries)],
	ids=lambda package: package.entries[0].package_id,
)
def test_behavior_class_uses_manifest_identity_and_services(package):
	from axc_agent_engine.extensions.base import BasePlugin

	module = importlib.import_module(f"{package.module}.plugin")
	classes = [
		value
		for value in vars(module).values()
		if isinstance(value, type) and issubclass(value, BasePlugin) and value.__module__ == module.__name__
	]
	assert len(classes) == 1
	behavior = classes[0]
	manifest = next(entry for entry in package.entries if entry.entrypoint == "behavior")
	assert behavior.manifest == manifest
	assert behavior.name == manifest.id
	assert behavior.display_name == manifest.name
	assert behavior.version == manifest.version
	assert {key.name for key in behavior.services} == set(manifest.requires) | set(manifest.provides)

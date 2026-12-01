"""Official plugin packages expose complete registration metadata. 官方插件包提供完整注册元数据。"""

import importlib
import json
from pathlib import Path

import pytest

from axc_agent_engine.kernel import load_manifest

PLUGIN_ROOT = Path(__file__).resolve().parents[2] / "axc_agent_engine" / "plugins"
PLUGIN_DIRECTORIES = tuple(
	sorted(path for path in PLUGIN_ROOT.iterdir() if path.is_dir() and not path.name.startswith("_"))
)


@pytest.mark.parametrize("directory", PLUGIN_DIRECTORIES, ids=lambda path: path.name)
def test_official_package_manifest_is_valid_and_documented(directory):
	manifest = directory / "manifest.json"
	data = json.loads(manifest.read_text())
	assert data["id"] == directory.name
	for entrypoint in data["entrypoints"]:
		load_manifest(manifest, entrypoint=entrypoint)
	for name in ("README.md", "README.zh-CN.md"):
		assert "[manifest.json](manifest.json)" in (directory / name).read_text()


@pytest.mark.parametrize("name", ["react", "risk_guard"])
def test_mixed_package_keeps_behavior_and_service_dependencies_separate(name):
	data = json.loads((PLUGIN_ROOT / name / "manifest.json").read_text())
	assert set(data["entrypoints"]) == {"behavior", "runtime"}
	assert data["entrypoints"]["behavior"]["provides"] == []
	assert data["entrypoints"]["runtime"]["provides"]


@pytest.mark.parametrize("name", ["memory", "compress", "reflexion", "output_format", "knowledge", "por"])
def test_auxiliary_model_consumers_declare_real_service_dependency(name):
	data = json.loads((PLUGIN_ROOT / name / "manifest.json").read_text())
	assert "runtime.auxiliary_model" in data["entrypoints"]["behavior"]["requires"]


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
	provider = importlib.import_module(f"axc_agent_engine.plugins.{name}.{module}").plugin
	data = json.loads((PLUGIN_ROOT / name / "manifest.json").read_text())["entrypoints"]["runtime"]
	assert {key.name for key in provider.provides} == set(data["provides"])
	assert {key.name for key in provider.requires} == set(data["requires"])


def test_task_runtime_factory_reads_its_manifest():
	from axc_agent_engine.adapters.storage.memory_tasks import InMemoryTaskStore
	from axc_agent_engine.adapters.storage.task_artifacts import InMemoryTaskArtifactStore
	from axc_agent_engine.plugins.task_runtime.plugin import task_runtime_plugin
	from axc_agent_engine.plugins.task_runtime.resources import TaskResources
	from axc_agent_engine.plugins.task_runtime.verification import VerifierRegistry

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
	"directory",
	[
		path
		for path in PLUGIN_DIRECTORIES
		if "behavior" in json.loads((path / "manifest.json").read_text())["entrypoints"]
	],
	ids=lambda path: path.name,
)
def test_behavior_class_uses_manifest_identity_and_services(directory):
	from axc_agent_engine.extensions.base import BasePlugin

	module = importlib.import_module(f"axc_agent_engine.plugins.{directory.name}.plugin")
	classes = [
		value
		for value in vars(module).values()
		if isinstance(value, type) and issubclass(value, BasePlugin) and value.__module__ == module.__name__
	]
	assert len(classes) == 1
	behavior = classes[0]
	manifest = load_manifest(directory / "manifest.json", entrypoint="behavior")
	assert behavior.manifest == manifest
	assert behavior.name == manifest.id
	assert behavior.display_name == manifest.name
	assert behavior.version == manifest.version
	assert {key.name for key in behavior.services} == set(manifest.requires) | set(manifest.provides)

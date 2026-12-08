"""Exercise layout checks independently of today's category tree. 独立于当前分类树验证插件布局规则。"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from axc_agent_engine.kernel import Kernel, ManifestError, Plugin
from tests.plugin_inventory import REQUIRED_FILES, discover_plugins, owner_of


def _package(root: Path, relative: str, identifier: str = "example") -> Path:
	directory = root / relative
	directory.mkdir(parents=True)
	for parent in (root, *directory.relative_to(root).parents):
		category = parent if parent == root else root / parent
		(category / "__init__.py").write_text('"""Category. 分类。"""\n__all__ = []\n')
	data = {
		"schema_version": 1,
		"id": identifier,
		"name": "示例插件",
		"name_en": "Example",
		"description": "测试插件夹具。",
		"description_en": "Fixture plugin.",
		"version": "1.0.0",
		"entrypoints": {
			label: {"id": f"{identifier}.{label}", "dependencies": [], "provides": [], "requires": []}
			for label in ("behavior", "runtime")
		},
	}
	(directory / "manifest.json").write_text(json.dumps(data))
	(directory / "plugin.py").write_text("raise RuntimeError('plugin code executed')\n")
	(directory / "__init__.py").write_text("from . import plugin\n")
	for name in ("README.md", "README.zh-CN.md"):
		(directory / name).write_text("Fixture plugin documentation. 测试插件说明。")
	return directory


@pytest.mark.parametrize("depth", [0, 1, 3, 5])
def test_discovery_uses_manifest_identity_at_any_depth(tmp_path, depth):
	root = tmp_path / "fixture_plugins"
	relative = "/".join([f"category_{index}" for index in range(depth)] + ["different_directory"])
	directory = _package(root, relative, "stable-id")
	packages = discover_plugins(root, "fixture_plugins")
	assert len(packages) == 1
	package = packages[0]
	assert package.root == directory and package.relative_path == Path(relative)
	assert package.module == "fixture_plugins." + relative.replace("/", ".")
	assert {entry.entrypoint for entry in package.entries} == {"behavior", "runtime"}
	assert all(entry.package_id == "stable-id" for entry in package.entries)
	assert owner_of(package.module, packages) is package
	assert owner_of(package.module + ".internal.worker", packages) is package
	assert owner_of(package.module + "_other", packages) is None
	assert owner_of("fixture_plugins", packages) is None


def test_importing_categories_does_not_import_or_execute_plugins(tmp_path):
	root = tmp_path / "fixture_plugins"
	_package(root, "one/two/three/four/plugin_dir")
	discover_plugins(root, "fixture_plugins")
	code = (
		f"import sys; sys.path.insert(0, {str(tmp_path)!r})\n"
		"import fixture_plugins.one.two.three.four\n"
		"assert 'fixture_plugins.one.two.three.four.plugin_dir' not in sys.modules\n"
	)
	subprocess.run([sys.executable, "-S", "-c", code], check=True, capture_output=True, text=True)


@pytest.mark.parametrize("name", REQUIRED_FILES)
def test_plugin_requires_complete_package_files(tmp_path, name):
	root = tmp_path / "plugins"
	directory = _package(root, "category/example")
	(directory / name).unlink()
	with pytest.raises(AssertionError, match="required file missing|business source has no owning manifest"):
		discover_plugins(root)


@pytest.mark.parametrize(
	"content", ["from .example import plugin", "import os", "def load(): pass", "__all__ = ['plugin']"]
)
def test_classification_initializers_cannot_import_or_define_business_code(tmp_path, content):
	root = tmp_path / "plugins"
	_package(root, "category/example")
	(root / "category/__init__.py").write_text(content)
	with pytest.raises(AssertionError, match="classification initializer"):
		discover_plugins(root)


def test_unowned_business_sources_fail_in_deep_categories(tmp_path):
	root = tmp_path / "plugins"
	_package(root, "one/two/three/example")
	(root / "one/two/worker.py").write_text("VALUE = 1")
	with pytest.raises(AssertionError, match="worker.py.*no owning manifest"):
		discover_plugins(root)


def test_nested_plugin_package_is_rejected(tmp_path):
	root = tmp_path / "plugins"
	outer = _package(root, "category/outer", "outer")
	_package(outer, "nested/inner", "inner")
	with pytest.raises(AssertionError, match="nested plugin manifests"):
		discover_plugins(root)


@pytest.mark.parametrize("mutation", ["unknown_field", "empty_entries", "invalid_second_entry", "duplicate_json_key"])
def test_every_manifest_entry_uses_standard_validation(tmp_path, mutation):
	root = tmp_path / "plugins"
	directory = _package(root, "category/example")
	path = directory / "manifest.json"
	data = json.loads(path.read_text())
	if mutation == "unknown_field":
		data["unexpected"] = True
	elif mutation == "empty_entries":
		data["entrypoints"] = {}
	elif mutation == "invalid_second_entry":
		data["entrypoints"]["runtime"]["requires"] = "not an array"
	path.write_text(json.dumps(data))
	if mutation == "duplicate_json_key":
		path.write_text(path.read_text().replace('"schema_version": 1', '"schema_version": 1, "schema_version": 1'))
	with pytest.raises(ManifestError):
		discover_plugins(root)


def test_package_identity_is_unique_across_categories(tmp_path):
	root = tmp_path / "plugins"
	_package(root, "one/example", "same")
	_package(root, "two/other", "same")
	with pytest.raises(AssertionError, match="Duplicate plugin package IDs"):
		discover_plugins(root)


async def test_entry_identity_conflicts_only_within_one_registration_scope(tmp_path):
	root = tmp_path / "plugins"
	_package(root, "one/example", "first")
	directory = _package(root, "two/other", "second")
	path = directory / "manifest.json"
	data = json.loads(path.read_text())
	data["entrypoints"]["runtime"]["id"] = "first.runtime"
	path.write_text(json.dumps(data))
	packages = discover_plugins(root)
	assert len(packages) == 2
	entries = [next(entry for entry in package.entries if entry.entrypoint == "runtime") for package in packages]
	started = []
	plugins = [Plugin(entry, lambda scope: started.append(scope)) for entry in entries]
	parent = Kernel()
	first, second = parent.child(), parent.child()
	try:
		first.mount_sync([plugins[0]])
		second.mount_sync([plugins[1]])
		assert len(started) == 2 and started[0] is not started[1]
		with pytest.raises(ValueError, match="Duplicate plugin: first.runtime"):
			first.mount_sync([plugins[1]])
		assert len(started) == 2
	finally:
		await parent.close()


@pytest.mark.parametrize("payload", [None, [], True, 1, "text", {}, {"entrypoints": []}, {"entrypoints": None}])
def test_invalid_manifest_shapes_are_rejected_by_standard_parser(tmp_path, payload):
	root = tmp_path / "plugins"
	directory = _package(root, "category/example")
	(directory / "manifest.json").write_text(json.dumps(payload))
	with pytest.raises(ManifestError):
		discover_plugins(root)


def test_invalid_manifest_json_is_not_treated_as_a_category(tmp_path):
	root = tmp_path / "plugins"
	directory = _package(root, "category/example")
	(directory / "manifest.json").write_text('{"id":')
	with pytest.raises(json.JSONDecodeError):
		discover_plugins(root)


def test_category_without_initializer_is_rejected(tmp_path):
	root = tmp_path / "plugins"
	_package(root, "one/two/example")
	(root / "one/two/__init__.py").unlink()
	with pytest.raises(AssertionError, match="classification package needs __init__.py"):
		discover_plugins(root)

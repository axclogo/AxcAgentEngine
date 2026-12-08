"""Cross-plugin imports use audited public contracts. 跨插件导入只使用审计过的公开契约。"""

import ast
import json
from importlib.util import resolve_name
from pathlib import Path

import pytest

from tests.plugin_inventory import discover_plugins, owner_of

ROOT = Path(__file__).resolve().parents[2] / "axc_agent_engine"
PACKAGES = discover_plugins(ROOT / "plugins")
PUBLIC_MODULES = frozenset(
	("task_runtime", name)
	for name in (
		"contracts",
		"models",
		"ports",
		"resources",
		"proposals",
		"schema",
		"declarations",
		"verification",
		"errors",
	)
) | frozenset(
	(name, "contracts")
	for name in (
		"video_project",
		"media_generation",
		"media_processing",
		"media_review",
		"video_production",
		"media_assets",
		"media_workflow",
		"app_project",
		"app_runtime",
		"app_release",
		"interaction_test",
		"godot",
		"game_services",
	)
)
FOUNDATION = {"kernel", "extensions", "plugin_support"}
HOST_COMPOSITION = ("axc_agent_engine.host", "axc_agent_engine.bundles")


def _public(module, packages):
	owner = owner_of(module, packages)
	return (
		owner is not None and (owner.entries[0].package_id, module.removeprefix(owner.module + ".")) in PUBLIC_MODULES
	)


def import_targets(source: str, module: str, *, package: bool = False, packages=PACKAGES) -> list[str]:
	parent = module if package else module.rpartition(".")[0]
	targets = []
	for node in ast.walk(ast.parse(source)):
		if isinstance(node, ast.Import):
			targets.extend(alias.name for alias in node.names)
		elif isinstance(node, ast.ImportFrom):
			name = resolve_name("." * node.level + (node.module or ""), parent) if node.level else node.module or ""
			owner = owner_of(name, packages)
			if owner is None or name == owner.module:
				targets.extend(f"{name}.{alias.name}" for alias in node.names)
			else:
				targets.append(name)
				if _public(name, packages):
					targets.extend(
						f"{name}.{alias.name}"
						for alias in node.names
						if alias.name.startswith("_") or alias.name == "*"
					)
	return targets


def violations(source: str, module: str, *, package: bool = False, packages=PACKAGES) -> list[str]:
	parts = module.split(".")
	foundation = len(parts) > 1 and parts[1] in FOUNDATION
	owner = owner_of(module, packages)
	public = _public(module, packages)
	invalid = []
	for target in import_targets(source, module, package=package, packages=packages):
		if (foundation or owner is not None) and any(
			target == entry or target.startswith(entry + ".") for entry in HOST_COMPOSITION
		):
			invalid.append(target)
			continue
		if target != "axc_agent_engine.plugins" and not target.startswith("axc_agent_engine.plugins."):
			continue
		target_owner = owner_of(target, packages)
		if foundation or target_owner is None or ((public or target_owner != owner) and not _public(target, packages)):
			invalid.append(target)
	return invalid


def test_plugins_and_foundation_respect_public_import_boundaries():
	errors = []
	for folder in ("plugins", *sorted(FOUNDATION)):
		for path in (ROOT / folder).rglob("*.py"):
			parts = list(path.relative_to(ROOT.parent).with_suffix("").parts)
			package = parts[-1] == "__init__"
			module = ".".join(parts[:-1] if package else parts)
			for target in violations(path.read_text(), module, package=package):
				errors.append(f"{path.relative_to(ROOT)} imports private implementation {target}")
	assert errors == []


def _write_package(root, relative, identifier):
	path = root / relative
	path.mkdir(parents=True)
	for parent in (path, *path.parents):
		if parent == root.parent:
			break
		(parent / "__init__.py").write_text("__all__ = []\n")
	for filename in ("plugin.py", "README.md", "README.zh-CN.md"):
		(path / filename).write_text("")
	(path / "manifest.json").write_text(
		json.dumps(
			{
				"schema_version": 1,
				"id": identifier,
				"name": identifier,
				"name_en": identifier,
				"description": "测试插件包。",
				"description_en": "test package",
				"version": "1.0.0",
				"entrypoints": {
					"behavior": {
						"id": identifier,
						"dependencies": [],
						"provides": [],
						"requires": [],
					}
				},
			}
		)
	)


@pytest.fixture(params=[0, 1, 3, 5])
def relocated_plugins(tmp_path, request):
	prefix = Path(*[f"category_{index}" for index in range(request.param)])
	for identifier in ("consumer", "provider"):
		_write_package(tmp_path, prefix / identifier, identifier)
	other = Path(*[f"runtime_{index}" for index in range(request.param)])
	_write_package(tmp_path, other / "task_runtime", "task_runtime")
	packages = discover_plugins(tmp_path)
	return packages, {item.entries[0].package_id: item.module for item in packages}


@pytest.mark.parametrize(
	"syntax",
	[
		"from {peer}.plugin import Provider",
		"import {peer}.plugin as implementation",
		"from {peer} import plugin as implementation",
		"from {peer}.host import HostResource",
		"from ..provider import plugin",
		"from .. import provider",
		"if TYPE_CHECKING:\n    from {peer}.plugin import Provider",
		"from {peer} import ReexportedImplementation",
	],
)
def test_private_imports_remain_forbidden_at_every_depth(relocated_plugins, syntax):
	packages, modules = relocated_plugins
	source = syntax.format(peer=modules["provider"])
	assert violations(source, modules["consumer"] + ".plugin", packages=packages)


@pytest.mark.parametrize(
	"syntax",
	[
		"from {task}.contracts import TASKS",
		"from {task} import contracts",
		"import {task}.models as task_models",
		"if TYPE_CHECKING:\n    from {task}.proposals import Delegation",
	],
)
def test_task_contracts_remain_allowed_across_categories(relocated_plugins, syntax):
	packages, modules = relocated_plugins
	assert (
		violations(syntax.format(task=modules["task_runtime"]), modules["consumer"] + ".plugin", packages=packages)
		== []
	)


def test_relative_cross_category_imports_preserve_contract_boundaries(relocated_plugins):
	packages, modules = relocated_plugins
	consumer = modules["consumer"]
	parent = "." * (len(consumer.split(".")) - 1)
	task = ".".join(modules["task_runtime"].split(".")[2:])
	assert violations(f"from {parent}{task} import contracts", consumer + ".plugin", packages=packages) == []
	assert violations(f"from {parent}{task} import domain", consumer + ".plugin", packages=packages)


@pytest.mark.parametrize("symbol", ["_private_helper", "*"])
def test_contract_private_names_are_not_reexported(relocated_plugins, symbol):
	packages, modules = relocated_plugins
	source = f"from {modules['task_runtime']}.schema import {symbol}"
	assert violations(source, modules["consumer"] + ".plugin", packages=packages)


def test_relative_contract_and_package_reexports_use_real_ownership(relocated_plugins):
	packages, modules = relocated_plugins
	task = modules["task_runtime"]
	assert violations("from . import models", task + ".contracts", packages=packages) == []
	assert violations("from .domain import Runtime", task + ".contracts", packages=packages)
	assert violations("from .plugin import Implementation", modules["provider"], package=True, packages=packages) == []
	category = modules["provider"].rpartition(".")[0]
	assert violations("from .provider.plugin import Implementation", category, package=True, packages=packages)
	for foundation in FOUNDATION:
		assert violations(
			f"from {task}.contracts import TASKS", f"axc_agent_engine.{foundation}.probe", packages=packages
		)


@pytest.mark.parametrize("entry", ["host", "bundles.builtin"])
@pytest.mark.parametrize(
	"syntax",
	[
		"from axc_agent_engine.{entry} import ReActPlugin",
		"import axc_agent_engine.{entry} as entrypoint",
		"from {relative}{entry} import ReActPlugin as implementation",
		"if TYPE_CHECKING:\n    from axc_agent_engine.{entry} import ReActPlugin",
	],
)
def test_host_composition_cannot_hide_plugin_imports(relocated_plugins, entry, syntax):
	packages, modules = relocated_plugins
	for module in (modules["consumer"] + ".plugin", *(f"axc_agent_engine.{name}.probe" for name in FOUNDATION)):
		relative = "." * len(module.rpartition(".")[0].split("."))
		assert violations(syntax.format(entry=entry, relative=relative), module, packages=packages)
		assert (
			violations("from axc_agent_engine.extensions.schema import ToolDefinition", module, packages=packages) == []
		)


@pytest.mark.parametrize("entry", ["host", "bundles"])
def test_package_alias_cannot_hide_host_composition(relocated_plugins, entry):
	packages, modules = relocated_plugins
	for module in (modules["consumer"] + ".plugin", *(f"axc_agent_engine.{name}.probe" for name in FOUNDATION)):
		assert violations(f"from axc_agent_engine import {entry} as facade", module, packages=packages)

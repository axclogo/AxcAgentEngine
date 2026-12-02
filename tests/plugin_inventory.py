"""Discover manifest-owned packages without importing business code. 不导入业务代码，按清单发现插件包。"""

import ast
import json
from dataclasses import dataclass
from pathlib import Path

from axc_agent_engine.kernel import PluginManifest, parse_manifest

REQUIRED_FILES = ("manifest.json", "plugin.py", "__init__.py", "README.md", "README.zh-CN.md")


@dataclass(frozen=True)
class PluginPackage:
	root: Path
	relative_path: Path
	module: str
	entries: tuple[PluginManifest, ...]


def _entries(path: Path) -> tuple[PluginManifest, ...]:
	text = path.read_text(encoding="utf-8")
	data = json.loads(text)
	labels = data.get("entrypoints") if isinstance(data, dict) else None
	if not isinstance(labels, dict) or not labels:
		parse_manifest(text, "behavior")
		raise AssertionError(f"{path}: invalid manifest was accepted")
	return tuple(parse_manifest(text, label) for label in labels)


def _check_category(directory: Path) -> None:
	initializer = directory / "__init__.py"
	assert initializer.is_file(), f"{directory}: classification package needs __init__.py"
	for path in directory.glob("*.py"):
		assert path == initializer, f"{path}: business source has no owning manifest"
	for node in ast.parse(initializer.read_text(encoding="utf-8"), filename=str(initializer)).body:
		if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
			continue
		assert (
			isinstance(node, ast.Assign)
			and len(node.targets) == 1
			and isinstance(node.targets[0], ast.Name)
			and node.targets[0].id == "__all__"
			and isinstance(node.value, (ast.List, ast.Tuple))
			and not node.value.elts
		), f"{initializer}: classification initializer may only contain documentation and empty __all__"


def _walk(directory: Path, root: Path, module_prefix: str) -> tuple[PluginPackage, ...]:
	manifest = directory / "manifest.json"
	if manifest.is_file():
		for name in REQUIRED_FILES:
			assert (directory / name).is_file(), f"{directory}: required file missing: {name}"
		nested = [path for path in directory.rglob("manifest.json") if path != manifest]
		assert not nested, f"{directory}: nested plugin manifests: {nested}"
		relative = directory.relative_to(root)
		module = ".".join((module_prefix, *relative.parts))
		return (PluginPackage(directory, relative, module, _entries(manifest)),)
	_check_category(directory)
	packages: list[PluginPackage] = []
	for child in sorted(directory.iterdir()):
		if child.is_dir() and child.name != "__pycache__" and not child.name.startswith("."):
			packages.extend(_walk(child, root, module_prefix))
	return tuple(packages)


def discover_plugins(root: Path, module_prefix: str = "axc_agent_engine.plugins") -> tuple[PluginPackage, ...]:
	"""Validate package boundaries at arbitrary category depth. 校验任意分类深度的插件边界。"""
	root = root.resolve()
	packages = _walk(root, root, module_prefix)
	identities = [package.entries[0].package_id for package in packages]
	assert len(identities) == len(set(identities)), "Duplicate plugin package IDs"
	return packages


def owner_of(module: str, packages: tuple[PluginPackage, ...]) -> PluginPackage | None:
	"""Resolve ownership by module segments, never by a fixed level. 按模块段判定归属，不假设固定层级。"""
	return next(
		(package for package in packages if module == package.module or module.startswith(package.module + ".")), None
	)

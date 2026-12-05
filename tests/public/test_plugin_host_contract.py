"""Freeze plugin host and sidecar contracts independently of implementation paths. 独立于实现路径冻结插件宿主与应用契约。"""

import ast
import dataclasses
import importlib
import inspect
import json
from enum import Enum
from pathlib import Path
from typing import is_typeddict

from pydantic import BaseModel

from axc_agent_engine.extensions.base import BasePlugin
from tests.plugin_inventory import discover_plugins
from tests.public.test_facade_contract import data_contract, interface_contract, signature_contract, type_name

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = Path(__file__).with_name("plugin_host_api.json")
PACKAGES = {package.entries[0].package_id: package for package in discover_plugins(ROOT / "axc_agent_engine/plugins")}
PLUGIN_MODULES = tuple(
	f"{package.module}.host"
	for package in PACKAGES.values()
	if (package.root / "host.py").is_file()
	and any(
		isinstance(node, ast.Assign)
		and any(isinstance(target, ast.Name) and target.id == "__all__" for target in node.targets)
		for node in ast.parse((package.root / "host.py").read_text()).body
	)
)
SIDECAR_MODULES = tuple(
	f"axc_agent_engine.sidecar.{name}"
	for name in (
		"agent_selector",
		"cost_optimizer",
		"distiller",
		"failure_miner",
		"orchestration",
		"eval",
		"multi_agent",
		"simulation",
	)
)
PUBLIC_MODULES = PLUGIN_MODULES + SIDECAR_MODULES


def class_contract(value, namespace):
	if issubclass(value, BasePlugin):
		return {"behavior": value.manifest.id, "constructor": signature_contract(value, namespace)}
	if issubclass(value, BaseException):
		result = {"exception_bases": [type_name(base) for base in value.__bases__]}
		if "__init__" in value.__dict__:
			result["constructor"] = signature_contract(value, namespace)
		return result
	if issubclass(value, Enum):
		return {"enum": {key: member.value for key, member in value.__members__.items()}}
	result = {}
	if is_typeddict(value) or dataclasses.is_dataclass(value) or issubclass(value, BaseModel):
		result["data"] = data_contract(value, namespace)
	if is_typeddict(value):
		return result
	if not issubclass(value, BaseModel):
		result["methods"] = interface_contract(value, namespace)
	if not getattr(value, "_is_protocol", False) and not issubclass(value, BaseModel):
		result["constructor"] = signature_contract(value, namespace)
	for name in ("__call__", "__aenter__", "__aexit__"):
		if name in value.__dict__:
			result[name] = signature_contract(value.__dict__[name], namespace)
	return result


def module_contract(module_name):
	module = importlib.import_module(module_name)
	result = {"exports": module.__all__, "members": {}}
	for name in module.__all__:
		value = getattr(module, name)
		if inspect.isclass(value):
			contract = class_contract(value, vars(module))
		elif inspect.isfunction(value):
			contract = signature_contract(value, vars(module))
		elif isinstance(value, (set, frozenset, tuple, list)):
			contract = {"value": sorted(value)}
		else:
			contract = {"type": type_name(value)}
		result["members"][name] = contract
	return result


def public_contract():
	return {name: module_contract(name) for name in PUBLIC_MODULES}


def test_plugin_and_sidecar_public_contracts_remain_frozen():
	assert public_contract() == json.loads(SNAPSHOT.read_text())
	for name in PUBLIC_MODULES:
		module = importlib.import_module(name)
		assert len(module.__all__) == len(set(module.__all__))
		assert not {"TASK_PROMPT_PREFIX", "EXTRACT_PROMPT", "OBSERVE_PROMPT", "build_action_prompt"} & set(
			module.__all__
		)


def test_every_plugin_host_export_is_used_by_an_executable_test():
	used = {name: set() for name in PUBLIC_MODULES}
	for path in (ROOT / "tests").rglob("*.py"):
		if path == Path(__file__).resolve():
			continue
		tree = ast.parse(path.read_text())
		references = {
			node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
		}
		for node in ast.walk(tree):
			if isinstance(node, ast.ImportFrom) and node.module in used:
				used[node.module].update(
					alias.name for alias in node.names if (alias.asname or alias.name) in references
				)
	missing = {name: sorted(set(importlib.import_module(name).__all__) - used[name]) for name in PUBLIC_MODULES}
	assert not {name: symbols for name, symbols in missing.items() if symbols}


def test_docs_list_each_frozen_plugin_and_sidecar_export():
	text = (ROOT / "docs/API_COVERAGE.md").read_text()
	for name in PUBLIC_MODULES:
		(row,) = [line for line in text.splitlines() if line.startswith(f"| `{name}` |")]
		assert all(f"`{symbol}`" in row for symbol in importlib.import_module(name).__all__)


def test_host_consumers_do_not_import_implementation_prompts():
	for root in (ROOT / "examples", ROOT / "axc_agent_engine/sidecar"):
		for path in root.rglob("*.py"):
			tree = ast.parse(path.read_text())
			for node in ast.walk(tree):
				if isinstance(node, ast.ImportFrom):
					assert not {"TASK_PROMPT_PREFIX", "EXTRACT_PROMPT", "OBSERVE_PROMPT"} & {
						item.name for item in node.names
					}, path

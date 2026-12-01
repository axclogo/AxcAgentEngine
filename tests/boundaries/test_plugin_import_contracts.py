"""Cross-plugin imports use audited public contracts. 跨插件导入只使用审计过的公开契约。"""

import ast
from importlib.util import resolve_name
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2] / "axc_agent_engine"
TASK_PUBLIC = frozenset(
	{
		"contracts",
		"models",
		"ports",
		"resources",
		"proposals",
		"schema",
		"declarations",
		"verification",
		"errors",
	}
)
PUBLIC_MODULES = frozenset(f"axc_agent_engine.plugins.task_runtime.{name}" for name in TASK_PUBLIC)
FOUNDATION = {"kernel", "extensions", "plugin_support"}


def import_targets(source: str, module: str, *, package: bool = False) -> list[str]:
	parent = module if package else module.rpartition(".")[0]
	targets = []
	for node in ast.walk(ast.parse(source)):
		if isinstance(node, ast.Import):
			targets.extend(alias.name for alias in node.names)
		elif isinstance(node, ast.ImportFrom):
			name = resolve_name("." * node.level + (node.module or ""), parent) if node.level else node.module or ""
			if (
				name in {"axc_agent_engine", "axc_agent_engine.plugins"}
				or len(name.split(".")) == 3
				and name.startswith("axc_agent_engine.plugins.")
			):
				targets.extend(f"{name}.{alias.name}" for alias in node.names)
			else:
				targets.append(name)
				if name in PUBLIC_MODULES:
					targets.extend(
						f"{name}.{alias.name}"
						for alias in node.names
						if alias.name.startswith("_") or alias.name == "*"
					)
	return targets


def violations(source: str, module: str, *, package: bool = False) -> list[str]:
	parts = module.split(".")
	foundation = len(parts) > 1 and parts[1] in FOUNDATION
	owner = parts[2] if len(parts) > 2 and parts[1] == "plugins" else None
	public = module in PUBLIC_MODULES
	invalid = []
	for target in import_targets(source, module, package=package):
		segments = target.split(".")
		if segments[:2] != ["axc_agent_engine", "plugins"]:
			continue
		if (
			foundation
			or len(segments) < 3
			or public
			and target not in PUBLIC_MODULES
			or segments[2] != owner
			and target not in PUBLIC_MODULES
		):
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


@pytest.mark.parametrize(
	"source",
	[
		"from axc_agent_engine.plugins.react.kernel import ReActKernel",
		"import axc_agent_engine.plugins.react.kernel as implementation",
		"from axc_agent_engine.plugins import react",
		"from ..react import kernel",
		"from .. import react",
		"from ..task_runtime import domain",
		"from ..task_runtime.schema import _private_helper",
		"from ..task_runtime.schema import *",
	],
)
def test_private_import_gate_catches_absolute_alias_and_relative_imports(source):
	assert violations(source, "axc_agent_engine.plugins.por.plugin")


@pytest.mark.parametrize(
	"source",
	[
		"from axc_agent_engine.plugins.task_runtime.contracts import TASKS",
		"from ..task_runtime import contracts",
		"from ..task_runtime.proposals import Delegation",
	],
)
def test_public_contract_imports_remain_allowed(source):
	assert violations(source, "axc_agent_engine.plugins.collaboration.plugin") == []


@pytest.mark.parametrize(
	"module",
	[
		"axc_agent_engine.extensions.strategy",
		"axc_agent_engine.plugin_support.receipts",
		"axc_agent_engine.plugins.task_runtime.contracts",
	],
)
def test_public_protocol_cannot_hide_a_private_implementation_dependency(module):
	assert violations("from axc_agent_engine.plugins.task_runtime.domain.runtime import TaskRuntime", module)

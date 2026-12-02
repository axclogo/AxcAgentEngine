"""Core dependency boundary tests for execution-kernel refactors."""

from __future__ import annotations

import tomllib
from pathlib import Path

from tests.plugin_inventory import discover_plugins

ROOT = next(path for path in Path(__file__).resolve().parents if (path / "pyproject.toml").exists())
PACKAGES = {item.entries[0].package_id: item for item in discover_plugins(ROOT / "axc_agent_engine/plugins")}


def _pyproject() -> dict:
	with (ROOT / "pyproject.toml").open("rb") as f:
		return tomllib.load(f)


def _dependencies() -> list[str]:
	data = _pyproject()["project"]
	deps = list(data.get("dependencies", []))
	for values in data.get("optional-dependencies", {}).values():
		deps.extend(values)
	return [dep.lower() for dep in deps]


def _source_contains(paths: list[Path], needles: tuple[str, ...]) -> list[str]:
	offenders: list[str] = []
	for root in paths:
		for path in root.rglob("*.py"):
			text = path.read_text(encoding="utf-8").lower()
			if any(needle in text for needle in needles):
				offenders.append(str(path.relative_to(ROOT)))
	return offenders


def test_large_agent_frameworks_are_not_dependencies():
	blocked = ("llama-index", "llamaindex", "langgraph", "crewai")
	deps = _dependencies()
	assert not any(any(name in dep for name in blocked) for dep in deps)


def test_pydantic_graph_is_only_planning_runtime_dependency():
	offenders = _source_contains(
		[
			ROOT / "axc_agent_engine/kernel",
			ROOT / "axc_agent_engine/extensions",
			PACKAGES["tool_runtime"].root,
			PACKAGES["model_runtime"].root,
		],
		("pydantic_graph", "pydantic-graph"),
	)
	assert offenders == []


def test_burr_is_only_workflow_adapter_dependency():
	offenders = _source_contains(
		[
			ROOT / "axc_agent_engine/kernel",
			PACKAGES["tool_runtime"].root,
			PACKAGES["por"].root,
		],
		("burr",),
	)
	assert offenders == []


def test_react_kernel_does_not_depend_on_planning_or_workflow():
	path = PACKAGES["react"].root / "kernel.py"
	text = path.read_text(encoding="utf-8")
	assert f"{PACKAGES['por'].module}.planning" not in text
	assert f"{PACKAGES['workflow_runtime'].module}.workflow" not in text

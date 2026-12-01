"""The root exposes only the generic plugin foundation. 根包只公开通用插件基座。"""

import ast
from pathlib import Path

import axc_agent_engine

ROOT = Path(__file__).resolve().parents[2]


def test_root_has_only_kernel_exports():
	assert set(axc_agent_engine.__all__) == {
		"Kernel",
		"Plugin",
		"PluginManifest",
		"Scope",
		"ServiceKey",
		"__version__",
		"load_manifest",
		"parse_manifest",
	}
	assert axc_agent_engine.Kernel().scope


def test_removed_concrete_entry_points_are_not_retained_as_compatibility_aliases():
	for name in ("Engine", "Agent", "TaskRuntime", "OpenAIClient", "PluginRegistry"):
		assert not hasattr(axc_agent_engine, name)
	for name in ("engine.py", "agent.py", "core", "tools", "llm", "workflow", "tasks", "planning", "runtime"):
		assert not (ROOT / "axc_agent_engine" / name).exists()


def test_package_init_files_only_export_symbols():
	offenders = []
	for path in (ROOT / "axc_agent_engine").rglob("__init__.py"):
		for node in ast.parse(path.read_text()).body:
			if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
				continue
			if isinstance(node, (ast.Import, ast.ImportFrom)):
				continue
			if isinstance(node, ast.Assign) and [getattr(t, "id", "") for t in node.targets] == ["__all__"]:
				continue
			offenders.append(f"{path}:{node.lineno}")
	assert offenders == []

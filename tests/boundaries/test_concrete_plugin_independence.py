"""Engine imports and resources must not select concrete plugins. 引擎导入与资源不选择具体插件实现。"""

import ast
from pathlib import Path
from typing import ClassVar

import pytest

ROOT = Path(__file__).resolve().parents[2] / "axc_agent_engine"
FILES = [
	ROOT / "engine.py",
	ROOT / "agent.py",
	*[p for folder in ("core", "runtime", "tools") for p in (ROOT / folder).rglob("*.py")],
]


@pytest.mark.parametrize("path", FILES, ids=lambda p: str(p.relative_to(ROOT)))
def test_engine_has_no_concrete_plugin_or_planning_import(path):
	for node in ast.walk(ast.parse(path.read_text())):
		names = (
			[node.module or ""]
			if isinstance(node, ast.ImportFrom)
			else [item.name for item in node.names]
			if isinstance(node, ast.Import)
			else []
		)
		assert not any(
			name.startswith(
				("axc_agent_engine.plugins.builtin", "axc_agent_engine.plugins.strategies", "axc_agent_engine.planning")
			)
			for name in names
		)


def test_removed_routing_configuration_cannot_silently_select_a_strategy():
	from pydantic import ValidationError

	from axc_agent_engine.core.schema import RuntimeConfig

	with pytest.raises(ValidationError, match="routing"):
		RuntimeConfig.model_validate({"routing": {"mode": "auto"}})


def test_tool_and_task_artifact_types_are_explicitly_distinct():
	from axc_agent_engine import ToolArtifactRef
	from axc_agent_engine.tasks import ArtifactRef

	assert ToolArtifactRef is not ArtifactRef


def test_exclusive_host_operation_must_be_declared():
	from axc_agent_engine.core.errors import PluginInitError
	from axc_agent_engine.plugins.base import BasePlugin
	from axc_agent_engine.plugins.registry import PluginRegistry

	class Invalid(BasePlugin):
		name = "invalid"
		exclusive_host_operations = ("undeclared",)
		config_schema: ClassVar = {"type": "object"}

	with pytest.raises(PluginInitError, match="exclusive_host_operations"):
		PluginRegistry().register(Invalid)

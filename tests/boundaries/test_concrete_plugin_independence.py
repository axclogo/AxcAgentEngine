"""Engine imports and resources must not select concrete plugins. 引擎导入与资源不选择具体插件实现。"""

import ast
from pathlib import Path

import pytest

from tests.manifests import behavior_manifest

ROOT = Path(__file__).resolve().parents[2] / "axc_agent_engine"
FILES = [
	ROOT / "__init__.py",
	*[p for folder in ("kernel", "extensions", "plugin_support") for p in (ROOT / folder).rglob("*.py")],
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
			name.startswith(("axc_agent_engine.plugins.", "axc_agent_engine.adapters.", "axc_agent_engine.bundles."))
			for name in names
		)


def test_removed_routing_configuration_cannot_silently_select_a_strategy():
	from pydantic import ValidationError

	from axc_agent_engine.extensions.schema import RuntimeConfig

	with pytest.raises(ValidationError, match="routing"):
		RuntimeConfig.model_validate({"routing": {"mode": "auto"}})


def test_tool_and_task_artifact_types_are_explicitly_distinct():
	from axc_agent_engine.extensions.tool_output import ToolArtifactRef
	from axc_agent_engine.plugins.runtime.task_runtime.models import ArtifactRef

	assert ToolArtifactRef is not ArtifactRef


def test_exclusive_host_operation_must_be_declared():
	from axc_agent_engine.extensions.base import BasePlugin
	from axc_agent_engine.extensions.config_schema import config_schema as make_config_schema
	from axc_agent_engine.extensions.errors import PluginInitError
	from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry

	class Invalid(BasePlugin):
		category = "capability"
		manifest = behavior_manifest("invalid")
		exclusive_host_operations = ("undeclared",)
		config_schema = make_config_schema([])

	with pytest.raises(PluginInitError, match="exclusive_host_operations"):
		PluginRegistry().register_plugin(Invalid)

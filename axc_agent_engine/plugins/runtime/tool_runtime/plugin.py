"""Tool registry provider. 工具注册表提供者。"""

from pathlib import Path

from axc_agent_engine.extensions.runtime_services import (
	TOOL_EXECUTOR,
	TOOL_POLICY,
	TOOL_POLICY_FACTORY,
	TOOL_REGISTRY_FACTORY,
)
from axc_agent_engine.extensions.tool_call import TOOL_PREVIEW
from axc_agent_engine.kernel import Plugin, Scope, load_manifest
from axc_agent_engine.plugins.runtime.tool_runtime.capability_policy import CapabilityPolicyEvaluator
from axc_agent_engine.plugins.runtime.tool_runtime.tools.orchestrator import execute_tool_calls
from axc_agent_engine.plugins.runtime.tool_runtime.tools.policy import evaluate_tool_policy
from axc_agent_engine.plugins.runtime.tool_runtime.tools.registry import ToolRegistry
from axc_agent_engine.plugins.runtime.tool_runtime.tools.runtime import preview_file_changes


def setup(scope: Scope) -> None:
	scope.provide(TOOL_REGISTRY_FACTORY, ToolRegistry)
	scope.provide(TOOL_EXECUTOR, execute_tool_calls)
	scope.provide(TOOL_POLICY, evaluate_tool_policy)
	scope.provide(TOOL_PREVIEW, preview_file_changes)
	scope.provide(TOOL_POLICY_FACTORY, CapabilityPolicyEvaluator)


plugin = Plugin(
	load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="runtime"),
	setup,
	services=(TOOL_REGISTRY_FACTORY, TOOL_EXECUTOR, TOOL_POLICY, TOOL_POLICY_FACTORY, TOOL_PREVIEW),
)

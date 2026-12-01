"""Explicit in-memory workflow provider. 显式内存工作流提供者。"""

from pathlib import Path

from axc_agent_engine.extensions.runtime_services import WORKFLOW_FACTORY
from axc_agent_engine.kernel import Plugin, Scope, load_manifest
from axc_agent_engine.plugins.workflow_runtime.workflow.memory_runtime import MemoryWorkflowRuntime


def setup(scope: Scope) -> None:
	scope.provide(WORKFLOW_FACTORY, MemoryWorkflowRuntime)


plugin = Plugin(
	load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="runtime"), setup, services=(WORKFLOW_FACTORY,)
)

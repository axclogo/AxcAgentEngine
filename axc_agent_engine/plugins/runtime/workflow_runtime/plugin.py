"""Explicit workflow factory service providers. 显式工作流工厂服务提供者。"""

from collections.abc import Callable
from pathlib import Path

from axc_agent_engine.extensions.runtime_services import WORKFLOW_FACTORY
from axc_agent_engine.extensions.workflow import WorkflowRuntime
from axc_agent_engine.kernel import Plugin, Scope, load_manifest
from axc_agent_engine.plugins.runtime.workflow_runtime.workflow.memory_runtime import MemoryWorkflowRuntime


def workflow_runtime_plugin(factory: Callable[[], WorkflowRuntime]) -> Plugin:
	"""Bind an explicit workflow factory through the manifest service. 通过清单服务绑定显式工作流工厂。"""

	def setup(scope: Scope) -> None:
		scope.provide(WORKFLOW_FACTORY, factory)

	return Plugin(
		load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="runtime"),
		setup,
		services=(WORKFLOW_FACTORY,),
	)


plugin = workflow_runtime_plugin(MemoryWorkflowRuntime)

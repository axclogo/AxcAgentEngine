"""Durable task service provider. 持久任务服务提供者。"""

from pathlib import Path

from axc_agent_engine.extensions.runtime_services import AGENT_LOOKUP, REACT_LOOP_FACTORY, TOOL_POLICY
from axc_agent_engine.kernel import Plugin, Scope, load_manifest
from axc_agent_engine.plugins.runtime.task_runtime.contracts import TASKS
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution import AgentTaskExecutor
from axc_agent_engine.plugins.runtime.task_runtime.domain.runtime import TaskRuntime
from axc_agent_engine.plugins.runtime.task_runtime.resources import TaskResources


def task_runtime_plugin(resources: TaskResources) -> Plugin:
	def setup(scope: Scope) -> None:
		executor = AgentTaskExecutor(scope.require(AGENT_LOOKUP), resources.run_options, resources.agent_resolver)
		runtime = TaskRuntime(resources, executor, executor.reconcile)
		scope.provide(TASKS, runtime)
		scope.before_close(runtime.close)
		scope.defer(runtime.close)

	return Plugin(
		load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="runtime"),
		setup,
		services=(TASKS, AGENT_LOOKUP, REACT_LOOP_FACTORY, TOOL_POLICY),
	)

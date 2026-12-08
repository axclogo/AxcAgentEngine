"""Failure recording preserves execution causes and control flow. 故障记录保留执行原因与控制流。"""

import asyncio
from unittest.mock import Mock

import pytest

from axc_agent_engine.bundles.default import create_runtime_kernel
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.events import Event
from axc_agent_engine.extensions.execution import ExecutionContext, ExecutionServices
from axc_agent_engine.extensions.runtime_ports import ModelCallerPort
from axc_agent_engine.extensions.strategy import ExecutionStrategyPlugin
from axc_agent_engine.extensions.workflow import WorkflowRunRequest, WorkflowStatus
from axc_agent_engine.plugins.runtime.agent_runtime.executor import Executor
from axc_agent_engine.plugins.runtime.agent_runtime.plugin_manager import PluginManager
from axc_agent_engine.plugins.runtime.agent_runtime.runtime.lifecycle import finish_cleanup
from axc_agent_engine.plugins.runtime.tool_runtime.tools.registry import ToolRegistry
from axc_agent_engine.plugins.runtime.workflow_runtime.workflow.memory_runtime import MemoryWorkflowRuntime
from tests.manifests import behavior_manifest


class CallbackStrategy(ExecutionStrategyPlugin):
	category = "strategy"
	manifest = behavior_manifest("lifecycle_test")

	def __init__(self, callback):
		self.callback = callback

	def create_loop(self, runtime):
		return self

	def run(self, message, state):
		return self.callback()


class RecordingHooks(BasePlugin):
	category = "capability"
	manifest = behavior_manifest("lifecycle_observer")

	def __init__(self, cleanup_error=None):
		self.cleanup_error = cleanup_error
		self.errors = []
		self.ended = []

	async def on_execution_end(self, ctx, result, error):
		self.ended.append((result, error))
		if self.cleanup_error is not None:
			raise self.cleanup_error

	async def on_error(self, ctx, error):
		self.errors.append(error)


def executor_for(callback, hooks):
	kernel = create_runtime_kernel()
	ctx = ExecutionContext(services=ExecutionServices(capabilities=kernel.scope))
	executor = Executor(
		Mock(spec=ModelCallerPort), ToolRegistry(), PluginManager([hooks]), ctx, CallbackStrategy(callback)
	)
	return kernel, executor


async def test_execution_error_and_end_hook_failure_are_both_preserved():
	original = RuntimeError("strategy failed")
	cleanup = OSError("end hook failed")
	hooks = RecordingHooks(cleanup)

	async def run():
		yield Event.delta("partial")
		raise original

	kernel, executor = executor_for(run, hooks)
	with pytest.raises(ExceptionGroup) as caught:
		async for _ in executor.run_stream("hello"):
			pass
	assert caught.value.exceptions == (original, cleanup)
	assert hooks.ended == [("", "strategy failed")]
	assert hooks.errors == [caught.value]
	await kernel.close()


async def test_success_inside_handled_exception_is_not_recorded_as_failure():
	hooks = RecordingHooks()
	workflow = MemoryWorkflowRuntime()

	async def run():
		yield Event.done("success")

	kernel, executor = executor_for(run, hooks)
	try:
		raise ValueError("already handled")
	except ValueError:
		events = [event async for event in executor.run_stream("hello")]
		workflow_events = [event async for event in workflow.run(WorkflowRunRequest(run_id="success", handler=run))]
	assert events[-1].content == workflow_events[-1].content == "success"
	assert hooks.errors == []
	assert hooks.ended == [("success", "")]
	assert await workflow.status("success") == WorkflowStatus.COMPLETED
	await kernel.close()


async def test_workflow_failure_is_recorded_without_replacing_original_exception():
	workflow = MemoryWorkflowRuntime()
	original = LookupError("handler failed")

	async def run():
		yield Event.delta("partial")
		raise original

	with pytest.raises(LookupError) as caught:
		async for _ in workflow.run(WorkflowRunRequest(run_id="failed", handler=run)):
			pass
	assert caught.value is original
	assert await workflow.status("failed") == WorkflowStatus.FAILED


@pytest.mark.parametrize("control", [GeneratorExit("closed"), asyncio.CancelledError("cancelled")])
async def test_control_flow_is_preserved_when_recording_cleanup_fails(control):
	async def cleanup():
		raise OSError("cleanup failed")

	async def run():
		try:
			raise control
		finally:
			await finish_cleanup(cleanup(), control)

	with pytest.raises(type(control)) as caught:
		await run()
	assert caught.value is control
	assert "OSError: cleanup failed" in control.__notes__[0]

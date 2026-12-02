"""Deterministic task contracts and real reference stores. 确定性任务契约和真实参考存储。"""

import pytest

from axc_agent_engine.adapters.storage.memory_tasks import InMemoryTaskStore
from axc_agent_engine.adapters.storage.sqlite_tasks import SQLiteTaskStore
from axc_agent_engine.plugins.runtime.task_runtime.domain.requirements import RequirementService
from axc_agent_engine.plugins.runtime.task_runtime.domain.service import TaskService
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	AcceptanceCheck,
	RequirementRef,
	RequirementRevision,
	TaskContract,
)


def contract(task_id="task", **changes):
	return TaskContract(
		scope_id="project",
		task_id=task_id,
		agent_name="worker",
		objective="执行需求并提供可验证结果",
		requirements=(RequirementRef(requirement_id="R1", revision=1),),
		output_schema={
			"type": "object",
			"properties": {"count": {"type": "integer", "minimum": 1}},
			"required": ["count"],
			"additionalProperties": False,
		},
		checks=(AcceptanceCheck(check_id="count", verifier_id="test_verifier", requirement_ids=("R1",)),),
		**changes,
	)


@pytest.fixture(params=["memory", "sqlite"])
async def store(request, tmp_path):
	if request.param == "memory":
		return InMemoryTaskStore()
	store = SQLiteTaskStore(tmp_path / "tasks.sqlite")
	await store.initialize()
	return store


@pytest.fixture
async def service(store):
	requirements = RequirementService(store, "project")
	await requirements.create(
		RequirementRevision(
			scope_id="project",
			requirement_id="R1",
			revision=1,
			source_text="计数必须为正整数。",
		)
	)
	return TaskService(store, "project")


def candidate_response(payload):
	"""Emit an explicit result tool call from deterministic fixture data. 确定性夹具显式提交工具调用。"""
	import json

	from tests.engine.test_engine_task_lifecycle import _response

	return _response(
		tool_calls=[
			{
				"id": "submit",
				"type": "function",
				"function": {
					"name": "submit_task_result",
					"arguments": payload if isinstance(payload, str) else json.dumps(payload),
				},
			}
		]
	)


async def submitted_event(payload):
	"""Drive the real kernel submission for stream-only test doubles. 流测试替身调用真实内核提交。"""
	import json

	from axc_agent_engine.extensions.events import Event
	from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import current_binding
	from axc_agent_engine.plugins.runtime.task_runtime.domain.result_tools import ResultTools
	from axc_agent_engine.plugins.runtime.tool_runtime.tools.executor import execute_tool

	args = json.loads(payload) if isinstance(payload, str) else payload
	result = await execute_tool(ResultTools(current_binding()).tools()[0], args)
	if not result.success:
		from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskExecutionError

		raise TaskExecutionError(result.error)
	return Event.done("Submitted")


def task_scope(runtime):
	from axc_agent_engine.bundles.default import create_runtime_kernel
	from axc_agent_engine.plugins.runtime.task_runtime.contracts import TASKS

	scope = create_runtime_kernel().scope
	scope.provide(TASKS, runtime)
	return scope


@pytest.fixture
def task_hooks():
	from axc_agent_engine.extensions.execution_hooks import bind_execution_hooks
	from axc_agent_engine.plugins.runtime.task_runtime.domain.execution_hooks import TaskExecutionHooks

	with bind_execution_hooks(TaskExecutionHooks()):
		yield

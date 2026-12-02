"""Overall acceptance requires a separate integration task. 整体验收必须通过独立集成任务。"""

from types import SimpleNamespace

import pytest

from axc_agent_engine.plugins.runtime.task_runtime.domain.execution import AgentTaskExecutor
from axc_agent_engine.plugins.runtime.task_runtime.domain.runtime import TaskRuntime
from axc_agent_engine.plugins.runtime.task_runtime.models import TaskStatus, TaskSubmission
from axc_agent_engine.sidecar.orchestration import OrchestrationPlan, OrchestrationService
from tests.task_fixtures import contract, submitted_event
from tests.tasks.test_runtime import resources, response


def plan():
	return OrchestrationPlan(
		tasks=(
			TaskSubmission(contract=contract("worker"), idempotency_key="worker"),
			TaskSubmission(
				contract=contract("integration").model_copy(update={"dependencies": ("worker",)}),
				idempotency_key="integration",
			),
		),
		integration_task_id="integration",
	)


async def test_worker_success_does_not_override_failed_integration(service):
	async def stream(*args, **kwargs):
		yield await submitted_event(response(2 if kwargs["options"].metadata["task_id"] == "integration" else 1))

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)))
	result = await OrchestrationService(runtime).execute(plan())
	assert result.status == TaskStatus.FAILED
	assert (await runtime.get_task("worker")).status == TaskStatus.ACCEPTED
	await runtime.close()


async def test_failed_worker_prevents_integration_and_is_not_completed(service):
	calls = []

	async def stream(*args, **kwargs):
		calls.append(kwargs["options"].metadata["task_id"])
		yield await submitted_event(response(2))

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)))
	result = await OrchestrationService(runtime).execute(plan())
	assert result.status == TaskStatus.BLOCKED
	assert calls == ["worker"]
	assert (await runtime.get_task("worker")).status == TaskStatus.FAILED
	await runtime.close()


def test_plan_cannot_omit_required_integration_dependencies():
	with pytest.raises(InvalidTaskError, match="depend"):
		OrchestrationPlan(
			tasks=(
				TaskSubmission(contract=contract("worker"), idempotency_key="worker"),
				TaskSubmission(contract=contract("integration"), idempotency_key="integration"),
			),
			integration_task_id="integration",
		)


from axc_agent_engine.plugins.runtime.task_runtime.errors import InvalidTaskError

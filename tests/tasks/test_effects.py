"""Unknown tool effects block acceptance and automatic retries. 工具效果未知时阻止验收和自动重试。"""

import pytest

from axc_agent_engine.extensions.errors import ExecutionCancelledError
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import TaskBinding
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError
from axc_agent_engine.plugins.runtime.task_runtime.models import ExecutionPolicy, TaskStatus
from tests.task_fixtures import contract
from tests.tasks.test_store_service import candidate


async def test_unknown_write_intent_prevents_candidate_submission(service):
	await service.submit(contract(), "key")
	lease = await service.claim("task", "worker", 1)
	binding = TaskBinding(contract(), lease, service, "original")
	effect = await binding.begin_write("external_write", {"amount": 1})
	await binding.finish_write(effect, False)
	with pytest.raises(TaskError, match="Unsettled") as failure:
		await candidate(service, lease)
	record = await service.get("task")
	assert record.attempts[-1].effects[0].status == "outcome_unknown"
	assert effect in str(failure.value) and "external_write" in str(failure.value)
	assert "reconcile_task" in str(failure.value)
	assert record.attempts[-1].result is None


async def test_cancellation_revokes_write_authority_before_worker_acknowledges(service):
	await service.submit(contract(), "key")
	lease = await service.claim("task", "worker", 1)
	binding = TaskBinding(contract(), lease, service, "original")
	record = await service.get("task")
	await service.cancel("task", record.state_version, "stop")
	with pytest.raises(ExecutionCancelledError, match="stop"):
		await binding.begin_write("external_write", {})
	with pytest.raises(ExecutionCancelledError, match="stop"):
		await binding.guard()
	assert (await service.get("task")).attempts[-1].effects == ()


async def test_rejected_result_with_known_writes_needs_host_reconciliation(service):
	item = contract().model_copy(update={"policy": ExecutionPolicy(max_attempts=2)})
	await service.submit(item, "key")
	lease = await service.claim("task", "worker", 1)
	binding = TaskBinding(item, lease, service, "original")
	effect = await binding.begin_write("external_write", {})
	await binding.finish_write(effect, True)
	await candidate(service, lease)
	record = await service.begin_verification(lease)
	from axc_agent_engine.plugins.runtime.task_runtime.models import VerificationRecord
	from axc_agent_engine.plugins.runtime.task_runtime.verification import result_hash

	check = VerificationRecord(
		check_id="count",
		verifier_id="test_verifier",
		contract_hash=item.digest,
		result_hash=result_hash(record.attempts[-1].result),
		passed=False,
		detail="Integration rejected",
	)
	rejected = await service.finish_verification(lease, (check,))
	assert rejected.status == TaskStatus.BLOCKED
	assert rejected.reason == "verification_rejected_with_effects"
	ready = await service.resolve("task", rejected.state_version, "safe_to_retry")
	assert ready.status == TaskStatus.READY

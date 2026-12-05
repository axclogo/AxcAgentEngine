"""Task planning owns its nested streams. 任务规划持有并及时关闭嵌套流。"""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from axc_agent_engine.extensions.events import Event
from axc_agent_engine.plugins.runtime.task_runtime.domain.por import ContractPORLoop


@pytest.mark.parametrize("cleanup_error", [False, True])
async def test_planning_consumer_close_waits_for_model_cleanup(cleanup_error):
	closed = []

	async def model(message):
		try:
			yield Event.delta("planning")
		finally:
			closed.append(True)
			if cleanup_error:
				raise RuntimeError("planning cleanup failed")

	runtime = SimpleNamespace(begin_round=Mock(), append_message=Mock(), call_model=model)
	loop = ContractPORLoop(runtime, Mock())
	loop._planning_prompt = lambda: "plan"
	stream = loop.run("task", None)
	await anext(stream)
	if cleanup_error:
		with pytest.raises(RuntimeError, match="planning cleanup failed"):
			await stream.aclose()
	else:
		await stream.aclose()
	assert closed == [True]


async def test_public_host_close_awaits_task_planning_stream_cleanup(tmp_path):
	from axc_agent_engine.host import EffectResolution, LLMStreamChunk
	from tests.acceptance.test_task_delivery import (
		DeliveryModel,
		compose,
		contract,
		load_agent,
		repository_at,
		requirement,
	)

	started, closed = asyncio.Event(), asyncio.Event()

	class PlanningModel(DeliveryModel):
		async def stream(self, messages, tools=None, **kwargs):
			try:
				yield LLMStreamChunk(content_delta="planning")
				started.set()
				await asyncio.Event().wait()
			finally:
				closed.set()

	workspace = repository_at(tmp_path)
	host, _ = await compose(tmp_path)
	try:
		await load_agent(host, tmp_path, "parent", PlanningModel([]), mode="por")
		await requirement(host.tasks)
		await host.tasks.submit_task(contract("parent", workspace), "parent")
		running = asyncio.create_task(host.tasks.execute_task("parent"))
		await asyncio.wait_for(started.wait(), 5)
		await host.close()
		assert closed.is_set()
		await asyncio.gather(running, return_exceptions=True)
	finally:
		await host.close()
	reopened, _ = await compose(tmp_path)
	try:
		record = await reopened.tasks.get_task("parent")
		assert record.status == "blocked" and record.cancellation_requested
		attempt = record.attempts[-1]
		assert attempt.reconciliation_required and not attempt.effects
		root = Path(attempt.workspace.root)
		assert root.exists() and list((root / "src").iterdir()) == [root / "src/.keep"]
		settled = await reopened.tasks.reconcile_effects(
			"parent", expected_version=record.state_version, resolution=EffectResolution.STOP_WITH_KNOWN_EFFECTS
		)
		assert settled.status == "cancelled"
		await reopened.tasks.release_workspace("parent", attempt_id=attempt.attempt_id)
		assert not root.exists()
	finally:
		await reopened.close()

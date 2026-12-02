"""Deadline provenance across real task effects and reconciliation. 真实任务效果与核对的期限错误来源。"""

import asyncio

import pytest

from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.host import ExecutionPolicy, ExecutionTimeoutError, LLMMessage, LLMResponse
from axc_agent_engine.plugins.runtime.task_runtime.domain.reconciliation_run import RECONCILIATION_PROMPT_PREFIX
from tests.acceptance.test_task_delivery import (
	DeliveryModel,
	DurableLedger,
	compose,
	contract,
	load_agent,
	repository_at,
	requirement,
	tool,
)


class DisconnectedLedger(DurableLedger):
	async def append_without_acknowledgement(self, args, context):
		self.path.write_text("delivered\n")
		return ToolOutput.error("External write acknowledgement lost")


class DeadlineModel(DeliveryModel):
	def __init__(self, mode):
		super().__init__([tool("external_write", {}), LLMResponse(message=LLMMessage(content="done"))])
		self.mode = mode
		self.failure = TimeoutError("provider cleanup timed out")
		self.reconciliations = 0

	async def chat(self, messages, tools=None, **kwargs):
		if not any(str(m.get("content", "")).startswith(RECONCILIATION_PROMPT_PREFIX) for m in messages):
			return await super().chat(messages, tools, **kwargs)
		self.reconciliations += 1
		if self.mode == "provider":
			raise self.failure
		try:
			await asyncio.Event().wait()
		except asyncio.CancelledError:
			if self.mode == "cleanup":
				raise self.failure
			raise


@pytest.mark.parametrize("mode", ["deadline", "provider", "cleanup"])
async def test_public_reconciliation_deadline_preserves_effects_and_provider_error(tmp_path, mode):
	repository_at(tmp_path)
	ledger = DisconnectedLedger(tmp_path / "ledger.txt")
	host, _ = await compose(tmp_path, ledger=ledger)
	model = DeadlineModel(mode)
	try:
		await load_agent(host, tmp_path, "external", model, "external")
		await requirement(host.tasks)
		await host.tasks.submit_task(
			contract("external", None, policy=ExecutionPolicy(execution_timeout_seconds=1)), "external"
		)
		with pytest.raises(ExecutionTimeoutError if mode == "deadline" else TimeoutError) as error:
			await host.tasks.execute_task("external")
		if mode != "deadline":
			assert error.value is model.failure
		record = await host.tasks.get_task("external")
		assert record.status == "blocked" and record.attempts[-1].reconciliation_required
		assert len(record.attempts[-1].effects) == 1
		assert record.reconciliation_runs[-1].status == "no_conclusion"
		assert record.reconciliation_runs[-1].error == str(error.value)
		assert ledger.path.read_text() == "delivered\n" and model.reconciliations == 1
	finally:
		await host.close()
	reopened, _ = await compose(tmp_path, ledger=ledger)
	try:
		assert await reopened.tasks.get_task("external") == record
	finally:
		await reopened.close()

"""Exercise repair deadlines without replacing model invocation. 不替换模型调用链，验证修复时限。"""

import asyncio

import pytest

from axc_agent_engine.host import AgentModels, ExecutionTimeoutError, LLMMessage, LLMResponse
from tests.acceptance.test_output_schema_configuration import configured_host
from tests.docs.models import ScriptedModel


class RepairProvider(ScriptedModel):
	def __init__(self, mode, error=None):
		super().__init__([])
		self.mode, self.error = mode, error
		self.started = asyncio.Event()
		self.finished = False

	async def chat(self, messages, tools=None, **options):
		self.requests.append((messages, tools, options))
		self.started.set()
		try:
			if self.mode == "supplier_error":
				raise self.error
			try:
				await asyncio.Future()
			except asyncio.CancelledError:
				if self.mode == "late_success":
					return LLMResponse(LLMMessage(content="0"))
				raise
		finally:
			self.finished = True
			if self.mode == "cleanup_error":
				raise self.error


@pytest.mark.parametrize("mode", ["supplier_error", "cleanup_error", "late_success", "deadline"])
@pytest.mark.parametrize("error_type", [RuntimeError, TimeoutError])
async def test_repair_deadline_preserves_supplier_failure_and_rejects_late_success(tmp_path, mode, error_type):
	original = error_type("supplier failure")
	utility = RepairProvider(mode, original)
	host, template, audit = configured_host(tmp_path, {"type": "number"})
	try:
		agent = await template.instantiate(
			models=AgentModels(default=ScriptedModel(["invalid"]), utility=utility),
			overrides={"plugins.output_format.repair_timeout": 0.01},
		)
		with pytest.raises(
			error_type if mode in {"supplier_error", "cleanup_error"} else ExecutionTimeoutError
		) as error:
			await agent.run("Return a number")
		if mode in {"supplier_error", "cleanup_error"}:
			assert error.value is original
		assert utility.finished and len(utility.requests) == 1
		assert await audit.list_events("output_format_validated") == []
	finally:
		await host.close()


@pytest.mark.parametrize("error_type", [RuntimeError, TimeoutError])
async def test_cancelling_public_run_during_repair_preserves_cleanup_error(tmp_path, error_type):
	original = error_type("supplier cancellation cleanup")
	utility = RepairProvider("cleanup_error", original)
	host, template, _ = configured_host(tmp_path, {"type": "number"})
	try:
		agent = await template.instantiate(
			models=AgentModels(default=ScriptedModel(["invalid"]), utility=utility),
		)
		operation = asyncio.create_task(agent.run("Return a number"))
		await utility.started.wait()
		operation.cancel()
		with pytest.raises(error_type) as error:
			await operation
		assert error.value is original and utility.finished
	finally:
		await host.close()


class EmptySizedModel(ScriptedModel):
	def __len__(self):
		return len(self.requests)


async def test_empty_sized_utility_model_is_used_for_public_output_repair(tmp_path):
	utility = EmptySizedModel(["17"])
	assert not utility
	host, template, audit = configured_host(tmp_path, {"type": "number"})
	try:
		agent = await template.instantiate(
			models=AgentModels(default=ScriptedModel(["invalid"]), utility=utility),
		)
		assert await agent.run("Return a number") == "17"
		assert len(utility.requests) == 1
		assert len(await audit.list_events("output_format_validated")) == 1
	finally:
		await host.close()

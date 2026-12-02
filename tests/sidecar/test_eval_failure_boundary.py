"""Operational evaluation failures stay distinct from host bugs. 评估运行故障与宿主程序错误保持区分。"""

import asyncio

import pytest

from axc_agent_engine.extensions.errors import ExecutionTimeoutError
from axc_agent_engine.host import (
	ConfigError,
	Event,
	ExecutionCancelledError,
	ExecutionError,
	LLMTimeoutError,
	MaxRoundsError,
	ProviderAuthError,
	ProviderBadRequestError,
	ProviderContractError,
	ProviderError,
	RetryableProviderError,
	ToolError,
)
from axc_agent_engine.sidecar.eval import EvalCase, EvalRunner
from axc_agent_engine.sidecar.eval.runner import EvalCaseExecutor


class FailingAgent:
	def __init__(self, error):
		self.error = error
		self.calls = []

	async def stream_run(self, message, **kwargs):
		self.calls.append(message)
		yield Event.tool_call("search", "call", {})
		yield Event.cost_update(2, 3)
		raise self.error


@pytest.mark.parametrize(
	"error_type",
	[
		ExecutionError,
		ExecutionTimeoutError,
		MaxRoundsError,
		ProviderError,
		RetryableProviderError,
		LLMTimeoutError,
		ToolError,
	],
)
async def test_expected_run_failure_records_partial_observations(error_type):
	result = await EvalCaseExecutor().run(FailingAgent(error_type("failed")), EvalCase("input"), "case")
	assert result.error == "failed"
	assert result.actual_tools == ["search"]
	assert (result.input_tokens, result.output_tokens) == (2, 3)
	assert result.actual_output == ""


@pytest.mark.parametrize(
	"error_type",
	[
		RuntimeError,
		ValueError,
		TypeError,
		AttributeError,
		AssertionError,
		ConfigError,
		ProviderAuthError,
		ProviderBadRequestError,
		ProviderContractError,
		ExecutionCancelledError,
		asyncio.CancelledError,
	],
)
async def test_programming_configuration_and_cancellation_errors_abort_suite(error_type):
	error = error_type("fatal")
	agent = FailingAgent(error)

	class Host:
		def get_agent(self, name):
			return agent

	with pytest.raises(error_type) as raised:
		await EvalRunner(Host(), "agent").run_cases([EvalCase("first"), EvalCase("second")])
	assert raised.value is error
	assert agent.calls == ["first"]

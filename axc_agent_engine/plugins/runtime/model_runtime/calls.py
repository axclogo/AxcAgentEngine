"""Attribute auxiliary model work without replacing injected providers. 不替换注入供应方，为辅助模型调用记录归属。"""

import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING

from axc_agent_engine.extensions.errors import ProviderContractError
from axc_agent_engine.extensions.events import Event, EventType
from axc_agent_engine.extensions.model_calls import bind_model_services
from axc_agent_engine.extensions.model_provider import ModelCallContext
from axc_agent_engine.extensions.schema import LLMResponse
from axc_agent_engine.plugin_support.context_budget import assert_context_budget

if TYPE_CHECKING:
	from axc_agent_engine.extensions.agent_ports import HookManagerPort
	from axc_agent_engine.extensions.execution import ExecutionContext

_reporting: ContextVar[bool] = ContextVar("auxiliary_reporting", default=False)

_run: ContextVar[tuple["ExecutionContext", "HookManagerPort"] | None] = ContextVar("auxiliary_model_run", default=None)


@contextmanager
def model_run(ctx: "ExecutionContext", hooks: "HookManagerPort"):
	"""Keep accounting local to the execution and its child tasks. 将用量归属限定到执行及其子任务。"""
	if ctx.services.capabilities is None:
		raise ValueError("Model accounting requires an explicit service scope")
	token = _run.set((ctx, hooks))
	try:
		with bind_model_services(ctx.services.capabilities):
			yield
	finally:
		_run.reset(token)


async def auxiliary_text(model, prompt: str, *, purpose: str, **kwargs) -> str:
	"""Auxiliary prompts are separate requests, never task submissions. 辅助提示是独立请求，不是任务结果提交。"""
	if _reporting.get():
		raise RuntimeError("Model calls cannot recurse from auxiliary telemetry hooks")
	if model is None:
		raise ValueError("Auxiliary model is required")
	messages = [{"role": "user", "content": prompt}]
	bound = _run.get()
	if bound is not None:
		ctx, _ = bound
		ctx.check_cancelled()
		assert_context_budget(messages, ctx.runtime.context_token_budget)
		from axc_agent_engine.extensions.execution_hooks import current_execution_hooks

		await current_execution_hooks().guard()
	started = time.monotonic()
	response = await model.chat(messages, context=ModelCallContext(purpose), **kwargs)
	if not isinstance(response, LLMResponse):
		raise TypeError("Auxiliary models must return LLMResponse text without tool calls")
	if bound is not None:
		await _record(bound, response, messages, (purpose, int((time.monotonic() - started) * 1000)))
	if response.message.tool_calls:
		raise TypeError("Auxiliary models cannot return tool calls")
	if not isinstance(response.message.content, str):
		raise ProviderContractError("Expected a text model response")
	return response.message.content


async def _record(bound, response: LLMResponse, messages: list[dict], call: tuple[str, int]) -> None:
	ctx, hooks = bound
	usage = {"input_tokens": response.usage.input_tokens, "output_tokens": response.usage.output_tokens}
	ctx.add_usage(usage["input_tokens"], usage["output_tokens"])
	metadata = {
		"purpose": call[0],
		"kind": "auxiliary",
		"call_usage": usage,
		"input_tokens": ctx.state.total_input_tokens,
		"output_tokens": ctx.state.total_output_tokens,
	}
	ctx.runtime.pending_events.append(Event(type=EventType.COST_UPDATE, metadata=metadata))
	token = _reporting.set(True)
	try:
		await hooks.post_llm_call(
			ctx,
			messages,
			{**response.message.to_dict(), "usage": usage, "purpose": call[0], "kind": "auxiliary"},
			call[1],
		)
	finally:
		_reporting.reset(token)

"""Rate-limited LLM provider wrapper. 带限流的模型供应方包装器。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from axc_agent_engine.adapters.llm.config import _validate_limits
from axc_agent_engine.extensions.model_provider import LLMProvider, ModelCallContext
from axc_agent_engine.extensions.schema import LLMResponse, LLMStreamChunk
from axc_agent_engine.extensions.tool_names import ToolNameMappingConfig
from axc_agent_engine.plugin_support.concurrency import RateLimiter
from axc_agent_engine.plugin_support.streams import managed_stream


class RateLimitedProvider:
	"""Wrap an LLMProvider with provider-level backpressure. 在模型供应方入口限制并发和请求速率。"""

	def __init__(
		self,
		inner: LLMProvider,
		max_concurrent: int | None = None,
		requests_per_minute: int | None = None,
		queue_timeout: float | None = None,
	) -> None:
		_validate_limits(max_concurrent, requests_per_minute, queue_timeout)
		self._inner = inner
		self._limiter = RateLimiter(max_concurrent or 0, requests_per_minute or 0, queue_timeout or 0.0)

	@property
	def model(self) -> str:
		return self._inner.model

	@property
	def tool_name_mapping(self) -> ToolNameMappingConfig | None:
		return self._inner.tool_name_mapping

	async def chat(
		self,
		messages: list[dict],
		tools: list[dict] | None = None,
		*,
		context: ModelCallContext | None = None,
		**kwargs: Any,
	) -> LLMResponse:
		async with self._limiter.slot():
			return await self._inner.chat(messages, tools, context=context, **kwargs)

	async def stream(
		self,
		messages: list[dict],
		tools: list[dict] | None = None,
		*,
		context: ModelCallContext | None = None,
		**kwargs: Any,
	) -> AsyncIterator[LLMStreamChunk]:
		async with (
			self._limiter.slot(),
			managed_stream(self._inner.stream(messages, tools, context=context, **kwargs)) as source,
		):
			async for chunk in source:
				yield chunk

	async def ask(self, prompt: str, **kwargs: Any) -> str:
		async with self._limiter.slot():
			return await self._inner.ask(prompt, **kwargs)

	async def close(self) -> None:
		await self._inner.close()

	@property
	def inner(self) -> LLMProvider:
		return self._inner

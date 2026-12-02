"""Unread HTTP bodies retain provider failure semantics. 未预读 HTTP 正文保留供应商失败语义。"""

from collections.abc import AsyncIterator

import httpx
import pytest

from axc_agent_engine.adapters.llm.client import OpenAIClient, OpenAIResponseParser
from axc_agent_engine.adapters.llm.config import LLMConfig
from axc_agent_engine.extensions.errors import (
	ProviderAuthError,
	ProviderBadRequestError,
	ProviderError,
	RetryableProviderError,
)
from axc_agent_engine.extensions.execution import ExecutionConfig, ExecutionContext
from axc_agent_engine.plugins.runtime.agent_runtime.plugin_manager import PluginManager
from axc_agent_engine.plugins.runtime.model_runtime.caller import LLMCaller


class UnreadBody(httpx.AsyncByteStream):
	def __init__(self, content: bytes) -> None:
		self.content = content
		self.reads = 0
		self.closed = False

	async def __aiter__(self) -> AsyncIterator[bytes]:
		self.reads += 1
		yield self.content

	async def aclose(self) -> None:
		self.closed = True


@pytest.mark.parametrize(
	"status,error",
	[
		(400, ProviderBadRequestError),
		(401, ProviderAuthError),
		(429, RetryableProviderError),
		(500, RetryableProviderError),
		(503, RetryableProviderError),
	],
)
async def test_unread_stream_error_preserves_status_body_and_category(status: int, error: type[Exception]) -> None:
	body = UnreadBody(b'{"error":{"message":"provider-specific reason"}}')
	response = httpx.Response(status, stream=body)
	assert not response.is_stream_consumed
	with pytest.raises(httpx.ResponseNotRead):
		_ = response.text
	client = OpenAIClient(LLMConfig(base_url="https://provider.test", api_key="test", model="test"))
	client._client = httpx.AsyncClient(
		base_url="https://provider.test", transport=httpx.MockTransport(lambda _: response)
	)
	try:
		with pytest.raises(error, match=f"{status}:.*provider-specific reason") as failure:
			_ = [chunk async for chunk in client.stream([])]
		assert isinstance(failure.value.__cause__, httpx.HTTPStatusError)
		assert failure.value.__cause__.response.status_code == status
		assert body.reads == 1
		assert body.closed
	finally:
		await client.close()


@pytest.mark.parametrize("stream", [False, True])
async def test_never_thinking_reaches_http_adapter(stream: bool) -> None:
	import json

	requests: list[dict] = []

	def respond(request: httpx.Request) -> httpx.Response:
		requests.append(json.loads(request.content))
		if stream:
			return httpx.Response(
				200, stream=UnreadBody(b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n')
			)
		return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

	client = OpenAIClient(
		LLMConfig(
			base_url="https://provider.test",
			api_key="test",
			model="test",
			extra_params={"thinking": {"type": "enabled"}},
		)
	)
	client._client = httpx.AsyncClient(base_url="https://provider.test", transport=httpx.MockTransport(respond))
	try:
		caller = LLMCaller(client, None, PluginManager([]))
		await caller.call(ExecutionContext(config=ExecutionConfig(stream=stream, thinking="never")), [], None)
		assert len(requests) == 1
		assert requests[0]["thinking"] == {"type": "disabled"}
	finally:
		await client.close()


@pytest.mark.parametrize("status,error", [(400, ProviderBadRequestError), (401, ProviderAuthError)])
async def test_permanent_stream_errors_are_not_retried_by_core(status: int, error: type[Exception]) -> None:
	requests: list[httpx.Request] = []

	def respond(request: httpx.Request) -> httpx.Response:
		requests.append(request)
		return httpx.Response(status, stream=UnreadBody(b'{"error":"original rejection"}'))

	client = OpenAIClient(LLMConfig(base_url="https://provider.test", api_key="test", model="test"))
	client._client = httpx.AsyncClient(base_url="https://provider.test", transport=httpx.MockTransport(respond))
	try:
		caller = LLMCaller(client, None, PluginManager([]))
		with pytest.raises(error, match=f"{status}:.*original rejection"):
			await caller.call(ExecutionContext(config=ExecutionConfig(stream=True)), [], None)
		assert len(requests) == 1
	finally:
		await client.close()


@pytest.mark.parametrize(
	"payload",
	[
		{"error": {"message": "generation failed"}},
		{"choices": [{"message": {"content": "incomplete"}, "finish_reason": "length"}]},
		{"choices": [{"message": {"content": "filtered"}, "finish_reason": "content_filter"}]},
	],
)
def test_buffered_response_cannot_hide_failed_generation(payload):
	with pytest.raises(ProviderError):
		OpenAIResponseParser().parse_response(payload)

"""Tests for StreamAggregator with LLMStreamChunk."""

import asyncio

import pytest

from axc_agent_engine.extensions.errors import LLMTimeoutError, ProviderError
from axc_agent_engine.extensions.schema import LLMStreamChunk, LLMUsage
from axc_agent_engine.plugins.runtime.model_runtime.aggregator import StreamAggregator


async def _make_stream(chunks: list[LLMStreamChunk]):
	for chunk in chunks:
		yield chunk


class TestStreamAggregator:
	@pytest.mark.asyncio
	async def test_empty_stream(self):
		agg = StreamAggregator()
		result = await agg.aggregate(_make_stream([]), idle_timeout=10)
		assert result.message == {"role": "assistant", "content": ""}
		assert result.thinking_content == ""
		assert result.has_content is False

	@pytest.mark.asyncio
	async def test_content_aggregation(self):
		chunks = [
			LLMStreamChunk(content_delta="Hello"),
			LLMStreamChunk(content_delta=" world"),
		]
		agg = StreamAggregator()
		result = await agg.aggregate(_make_stream(chunks), idle_timeout=10)
		assert result.message["content"] == "Hello world"
		assert result.has_content is True

	@pytest.mark.asyncio
	async def test_thinking_aggregation(self):
		chunks = [
			LLMStreamChunk(thinking_delta="Let me think"),
			LLMStreamChunk(thinking_delta=" about this"),
			LLMStreamChunk(content_delta="Answer"),
		]
		agg = StreamAggregator()
		result = await agg.aggregate(_make_stream(chunks), idle_timeout=10)
		assert result.thinking_content == "Let me think about this"
		assert result.message["content"] == "Answer"

	@pytest.mark.asyncio
	async def test_tool_calls_aggregation(self):
		chunks = [
			LLMStreamChunk(
				tool_call_delta={"index": 0, "id": "tc-1", "function": {"name": "file_read", "arguments": ""}}
			),
			LLMStreamChunk(tool_call_delta={"index": 0, "function": {"arguments": '{"path":'}}),
			LLMStreamChunk(tool_call_delta={"index": 0, "function": {"arguments": '"a.txt"}'}}),
		]
		previews = []

		async def on_delta(event_type, content, metadata):
			if event_type == "tool_args_delta":
				previews.append((content, metadata))

		agg = StreamAggregator()
		result = await agg.aggregate(_make_stream(chunks), idle_timeout=10, on_delta=on_delta)
		assert "tool_calls" in result.message
		tc = result.message["tool_calls"][0]
		assert tc["id"] == "tc-1"
		assert tc["function"]["name"] == "file_read"
		assert tc["function"]["arguments"] == '{"path":"a.txt"}'
		assert previews[-1][1]["arguments_preview"] == '{"path":"a.txt"}'

	@pytest.mark.asyncio
	async def test_multiple_tool_calls(self):
		chunks = [
			LLMStreamChunk(
				tool_call_delta={
					"tool_calls": [
						{"index": 0, "id": "tc-1", "function": {"name": "a", "arguments": "{}"}},
						{"index": 1, "id": "tc-2", "function": {"name": "b", "arguments": "{}"}},
					]
				}
			),
		]
		agg = StreamAggregator()
		result = await agg.aggregate(_make_stream(chunks), idle_timeout=10)
		assert len(result.message["tool_calls"]) == 2

	@pytest.mark.asyncio
	async def test_usage_aggregation(self):
		chunks = [
			LLMStreamChunk(content_delta="hi", usage=LLMUsage(input_tokens=10, output_tokens=5)),
		]
		agg = StreamAggregator()
		result = await agg.aggregate(_make_stream(chunks), idle_timeout=10)
		assert result.usage_input == 10
		assert result.usage_output == 5

	@pytest.mark.asyncio
	async def test_cached_tokens(self):
		chunks = [
			LLMStreamChunk(usage=LLMUsage(input_tokens=100, output_tokens=0, cached_tokens=50)),
			LLMStreamChunk(content_delta="x"),
		]
		agg = StreamAggregator()
		result = await agg.aggregate(_make_stream(chunks), idle_timeout=10)
		assert result.cached_tokens == 50

	@pytest.mark.asyncio
	async def test_cache_metadata_is_preserved(self):
		chunks = [
			LLMStreamChunk(
				usage=LLMUsage(input_tokens=100, output_tokens=0, cached_tokens=50),
				metadata={"cache_type": "write", "tokens": 50},
			),
		]
		agg = StreamAggregator()
		result = await agg.aggregate(_make_stream(chunks), idle_timeout=10)
		assert result.usage_metadata["cache_type"] == "write"
		assert result.usage_metadata["tokens"] == 50

	@pytest.mark.asyncio
	async def test_idle_timeout_rejects_partial(self):
		async def slow_stream():
			yield LLMStreamChunk(content_delta="a")
			await asyncio.sleep(10)
			yield LLMStreamChunk(content_delta="b")

		agg = StreamAggregator()
		with pytest.raises(LLMTimeoutError):
			await agg.aggregate(slow_stream(), idle_timeout=0.1)

	@pytest.mark.asyncio
	async def test_idle_timeout_no_content_raises(self):
		async def empty_slow_stream():
			await asyncio.sleep(10)
			yield LLMStreamChunk(content_delta="b")

		agg = StreamAggregator()
		with pytest.raises(LLMTimeoutError):
			await agg.aggregate(empty_slow_stream(), idle_timeout=0.1)

	@pytest.mark.asyncio
	async def test_max_chunks_rejects_partial(self):
		async def many_chunks():
			while True:
				yield LLMStreamChunk(content_delta="x")

		agg = StreamAggregator()
		with pytest.raises(ProviderError, match="max chunks"):
			await agg.aggregate(many_chunks(), idle_timeout=60)


@pytest.mark.parametrize("length", [512_000, 512_001])
async def test_content_limit_accepts_exact_boundary_and_always_closes_stream(length):
	closed = []

	async def chunks():
		try:
			yield LLMStreamChunk(content_delta="x" * length)
		finally:
			closed.append(True)

	if length == 512_000:
		result = await StreamAggregator().aggregate(chunks(), idle_timeout=10)
		assert len(result.message["content"]) == length
	else:
		with pytest.raises(ProviderError, match="max content length"):
			await StreamAggregator().aggregate(chunks(), idle_timeout=10)
	assert closed == [True]


async def test_chunk_limit_accepts_exact_boundary():
	chunks = [LLMStreamChunk(content_delta="x")] * 20_000
	result = await StreamAggregator().aggregate(_make_stream(chunks), idle_timeout=10)
	assert result.message["content"] == "x" * 20_000

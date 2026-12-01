"""SSE presentation retains usage, ordering and iterator ownership. SSE 展示保留用量、顺序与迭代器归属。"""

import asyncio
import json

import pytest

from axc_agent_engine.adapters.api.routes.chat import ChatMessage, ChatRequest, _stream_response
from axc_agent_engine.extensions.events import Event, EventType


def request():
	return ChatRequest(
		model="local", messages=[ChatMessage(role="user", content="go")], stream_options={"include_usage": True}
	)


async def test_http_disconnect_closes_suspended_agent_iterator():
	closed = asyncio.Event()

	class Agent:
		async def stream_with_messages(self, *args, **kwargs):
			try:
				yield Event.delta("partial")
				await asyncio.Event().wait()
			finally:
				closed.set()

	stream = _stream_response(Agent(), [], request(), {})
	await anext(stream)
	await anext(stream)
	await stream.aclose()
	assert closed.is_set()


@pytest.mark.parametrize("terminal", [EventType.DONE, EventType.CANCELLED, EventType.ERROR])
async def test_stream_reset_and_terminal_usage_preserve_wire_protocol(terminal):
	class Agent:
		async def stream_with_messages(self, *args, **kwargs):
			yield Event.delta("old plan")
			yield Event(type=EventType.PLAN_CREATED)
			yield Event.delta("he")
			yield Event.tool_args_preview("lookup", "call", arguments_preview="{", arguments_delta="{", index=2)
			yield Event.tool_args_preview(
				"lookup", "call", arguments_preview='{"query":"中文"}', arguments_delta='"query":"中文"}', index=2
			)
			yield Event.tool_call("lookup", "call", {"query": "中文"})
			yield Event(type=terminal, content="hello", metadata={"usage": {"input_tokens": 5, "output_tokens": 3}})

	wire = [item async for item in _stream_response(Agent(), [], request(), {})]
	assert wire[-1] == "data: [DONE]\n\n"
	chunks = [json.loads(item.removeprefix("data: ")) for item in wire[:-1]]
	assert len({item["id"] for item in chunks}) == 1
	assert chunks[0]["choices"][0]["delta"] == {"role": "assistant"}
	calls = [
		item["choices"][0]["delta"]["tool_calls"][0]
		for item in chunks
		if item["choices"] and "tool_calls" in item["choices"][0]["delta"]
	]
	assert len(calls) == 2
	assert [call["index"] for call in calls] == [0, 0]
	assert calls[0]["id"] == "call" and "id" not in calls[1]
	assert json.loads("".join(call["function"]["arguments"] for call in calls)) == {"query": "中文"}
	usage = [item["usage"] for item in chunks if "usage" in item]
	assert usage == (
		[] if terminal == EventType.ERROR else [{"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}]
	)
	if terminal == EventType.DONE:
		assert any(item["choices"] and item["choices"][0]["delta"].get("content") == "llo" for item in chunks)
	else:
		assert any(item.get("axc_event", {}).get("type") == terminal.value for item in chunks)

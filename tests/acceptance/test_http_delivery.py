"""HTTP requests must not turn unfinished model output into file delivery. HTTP 请求不能把未完成模型输出当成交付。"""

import asyncio
import json
from contextlib import asynccontextmanager

import httpx
import pytest
import yaml
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from axc_agent_engine.adapters.api.app import create_app
from axc_agent_engine.adapters.llm.client import OpenAIClient
from axc_agent_engine.adapters.llm.config import LLMConfig
from axc_agent_engine.bundles.default import create_host
from axc_agent_engine.extensions.events import EventType
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.plugins.general.integration.builtin_tools.plugin import BuiltinToolsPlugin
from axc_agent_engine.plugins.general.reasoning.react.plugin import ReActPlugin
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
from tests.acceptance.http_host import serve


def frame(delta, finish=None):
	return "data: " + json.dumps({"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}) + "\n\n"


class ModelEndpoint:
	def __init__(self):
		self.requests = []
		self.release = asyncio.Event()
		self.closed = asyncio.Event()
		self.app = FastAPI()
		self.app.post("/v1/chat/completions")(self.respond)

	async def respond(self, request: Request):
		body = await request.json()
		self.requests.append(body)
		if not body.get("stream"):
			return JSONResponse(self.buffered_response(body))
		return StreamingResponse(self.chunks(body), media_type="text/event-stream")

	def buffered_response(self, body):
		mode = next(item["content"] for item in reversed(body["messages"]) if item["role"] == "user")
		if mode == "error":
			return {"error": {"message": "upstream generation failed"}}
		if body["messages"][-1]["role"] == "tool":
			return {"choices": [{"message": {"content": "delivered"}, "finish_reason": "stop"}]}
		call = {
			"id": "write-1",
			"type": "function",
			"function": {
				"name": "file_write",
				"arguments": json.dumps({"path": "delivered.txt", "content": "verified delivery"}),
			},
		}
		return {
			"choices": [
				{
					"message": {"tool_calls": [call]},
					"finish_reason": mode if mode in {"length", "content_filter"} else "tool_calls",
				}
			]
		}

	async def chunks(self, body):
		messages = body["messages"]
		last_user = max(i for i, item in enumerate(messages) if item["role"] == "user")
		mode = messages[last_user]["content"]
		if any(item["role"] == "tool" for item in messages[last_user:]):
			yield frame({"content": "delivered"}, "stop")
		else:
			arguments = {"path": "delivered.txt", "content": "verified delivery"}
			yield frame(
				{
					"tool_calls": [
						{
							"index": 0,
							"id": "write-1",
							"type": "function",
							"function": {"name": "file_write", "arguments": json.dumps(arguments)},
						}
					]
				}
			)
			if mode == "stall":
				try:
					await self.release.wait()
				finally:
					self.closed.set()
			if mode == "eof":
				return
			if mode == "error":
				yield 'data: {"error":{"message":"upstream generation failed"}}\n\n'
			else:
				yield frame({}, mode if mode in {"length", "content_filter"} else "tool_calls")
		yield "data: [DONE]\n\n"


@asynccontextmanager
async def application(tmp_path, endpoint):
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, BuiltinToolsPlugin])
	config = {
		"name": "delivery",
		"runtime": {
			"workspace": str(tmp_path),
			"allowed_capabilities": ["file_write"],
			"stream_idle_timeout": 1,
		},
		"plugins": {"react": {"enabled": True}, "builtin_tools": {"enabled": True, "load": ["file_write"]}},
	}
	(tmp_path / "delivery.yaml").write_text(yaml.safe_dump(config))
	async with serve(endpoint.app) as upstream:
		model = OpenAIClient(LLMConfig(upstream + "/v1", "acceptance", "controlled-model"))
		host = create_host(plugin_registry=registry)
		try:
			async with (
				serve(create_app(host, AgentModels(default=model), str(tmp_path))) as url,
				httpx.AsyncClient(base_url=url, timeout=10) as client,
			):
				yield client
		finally:
			endpoint.release.set()
			await host.close()
			await model.close()


def request(mode, stream=False):
	return {"model": "delivery", "messages": [{"role": "user", "content": mode}], "stream": stream}


async def test_real_http_agent_tools_deliver_file(tmp_path):
	endpoint = ModelEndpoint()
	async with application(tmp_path, endpoint) as client:
		response = await client.post("/v1/chat/completions", json={**request("complete"), "max_tokens": 17})
		assert response.status_code == 200, response.text
		assert response.json()["choices"][0]["message"]["content"] == "delivered"
		assert (tmp_path / "delivered.txt").read_text() == "verified delivery"
		assert len(endpoint.requests) == 2
		assert [item["max_tokens"] for item in endpoint.requests] == [17, 17]
		assert any(item["role"] == "tool" for item in endpoint.requests[-1]["messages"])


@pytest.mark.parametrize("mode", ["stall", "eof", "error", "length", "content_filter"])
async def test_unfinished_model_call_cannot_write_or_report_delivery(tmp_path, mode):
	endpoint = ModelEndpoint()
	async with application(tmp_path, endpoint) as client:
		response = await client.post("/v1/chat/completions", json=request(mode))
		assert (response.status_code, (tmp_path / "delivered.txt").exists()) == (500, False), response.text
		assert len(endpoint.requests) == 1
		response = await client.post("/v1/chat/completions", json=request("complete"))
		assert response.status_code == 200, response.text
		assert (tmp_path / "delivered.txt").read_text() == "verified delivery"


@pytest.mark.parametrize("mode", ["stall", "eof", "error", "length", "content_filter"])
async def test_sse_unfinished_model_call_reports_error_without_write(tmp_path, mode):
	endpoint = ModelEndpoint()
	async with application(tmp_path, endpoint) as client:
		response = await client.post("/v1/chat/completions", json=request(mode, stream=True))
		frames = [
			json.loads(line[6:])
			for line in response.text.splitlines()
			if line.startswith("data: ") and line != "data: [DONE]"
		]
		terminals = [
			choice["finish_reason"] for item in frames for choice in item["choices"] if choice.get("finish_reason")
		]
		assert terminals == ["error"], response.text
		assert response.text.endswith("data: [DONE]\n\n")
		assert not (tmp_path / "delivered.txt").exists()
		assert len(endpoint.requests) == 1
		response = await client.post("/v1/chat/completions", json=request("complete"))
		assert response.status_code == 200, response.text
		assert (tmp_path / "delivered.txt").read_text() == "verified delivery"


async def test_http_disconnect_closes_upstream_without_writing_and_session_can_run_again(tmp_path):
	endpoint = ModelEndpoint()
	async with application(tmp_path, endpoint) as client:
		body = {**request("stall", stream=True), "session_id": "disconnect"}
		async with client.stream("POST", "/v1/chat/completions", json=body) as response:
			async for line in response.aiter_lines():
				if '"tool_calls"' in line:
					break
		await asyncio.wait_for(endpoint.closed.wait(), 5)
		assert not (tmp_path / "delivered.txt").exists()
		response = await client.post("/v1/chat/completions", json={**request("complete"), "session_id": "disconnect"})
		assert response.status_code == 200, response.text
		assert (tmp_path / "delivered.txt").read_text() == "verified delivery"


@pytest.mark.parametrize("mode", ["complete", "error", "length", "content_filter"])
async def test_buffered_upstream_generation_is_accepted_only_when_complete(tmp_path, mode):
	endpoint = ModelEndpoint()
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, BuiltinToolsPlugin])
	path = tmp_path / "buffered.yaml"
	path.write_text(
		yaml.safe_dump(
			{
				"name": "buffered",
				"runtime": {"workspace": str(tmp_path), "allowed_capabilities": ["file_write"]},
				"plugins": {"react": {"enabled": True}, "builtin_tools": {"enabled": True, "load": ["file_write"]}},
			}
		)
	)
	async with serve(endpoint.app) as upstream:
		model = OpenAIClient(LLMConfig(upstream + "/v1", "acceptance", "controlled-model"))
		host = create_host(plugin_registry=registry)
		try:
			agent = await host.load_agent_template(str(path)).instantiate(models=AgentModels(default=model))
			events = [event async for event in agent.stream_run(mode, options=RunOptions(stream=False))]
			terminals = [event.type for event in events if event.type in {EventType.DONE, EventType.ERROR}]
			if mode == "complete":
				assert terminals == [EventType.DONE]
				assert (tmp_path / "delivered.txt").read_text() == "verified delivery"
			else:
				assert terminals == [EventType.ERROR]
				assert not (tmp_path / "delivered.txt").exists()
				assert len(endpoint.requests) == 1
			assert all(not item.get("stream") for item in endpoint.requests)
		finally:
			await host.close()
			await model.close()


from axc_agent_engine.extensions.run_request import RunOptions

"""HTTP callers use the same typed host contract. HTTP 调用遵循同一宿主类型契约。"""

import asyncio
import json

import httpx
import pytest

from axc_agent_engine.adapters.api.app import create_app
from axc_agent_engine.host import AgentModels, LLMStreamChunk, PluginRegistry, ReActPlugin, create_host
from tests.public.test_resources import Model


class HTTPModel(Model):
	async def stream(self, messages, tools=None, **kwargs):
		yield LLMStreamChunk(content_delta=messages[-1]["content"])


@pytest.fixture
async def public_api(tmp_path):
	(tmp_path / "lazy.yaml").write_text("name: lazy\nplugins: {react: {enabled: true}}\n")
	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	host = create_host(plugin_registry=registry)
	app = create_app(host, models=AgentModels(default=HTTPModel()), agents_dir=str(tmp_path))
	try:
		async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
			yield host, client
	finally:
		await host.close()


async def test_concurrent_first_requests_load_one_agent_and_all_complete(public_api):
	host, client = public_api

	async def send(index):
		response = await client.post(
			"/v1/chat/completions", json={"model": "lazy", "messages": [{"role": "user", "content": str(index)}]}
		)
		assert response.status_code == 200, response.text
		return response.json()["choices"][0]["message"]["content"]

	assert await asyncio.gather(*(send(index) for index in range(8))) == [str(index) for index in range(8)]
	assert len(host.list_agents()) == 1
	assert host.get_agent("lazy").registered_name == "lazy"


@pytest.mark.parametrize(
	"message",
	[
		{"role": "unknown", "content": "hi"},
		{"role": "user", "content": "hi", "unsupported": True},
		{"role": "user", "content": "hi", "tool_calls": "invalid"},
	],
)
async def test_bad_messages_are_rejected_before_loading_agent(public_api, message):
	host, client = public_api
	response = await client.post("/v1/chat/completions", json={"model": "lazy", "messages": [message]})
	assert response.status_code == 422
	assert host.list_agents() == []


@pytest.mark.parametrize("count", [0, -1, True, 1.5, "1"])
async def test_invalid_completion_count_fails_before_loading_agent(public_api, count):
	host, client = public_api
	response = await client.post(
		"/v1/chat/completions",
		json={"model": "lazy", "messages": [{"role": "user", "content": "hi"}], "n": count},
	)
	assert response.status_code == 422
	assert host.list_agents() == []


@pytest.mark.parametrize("usage", ["false", 0, 1, None])
async def test_invalid_usage_option_fails_before_loading_agent(public_api, usage):
	host, client = public_api
	response = await client.post(
		"/v1/chat/completions",
		json={
			"model": "lazy",
			"messages": [{"role": "user", "content": "hi"}],
			"stream": True,
			"stream_options": {"include_usage": usage},
		},
	)
	assert response.status_code == 422
	assert host.list_agents() == []


@pytest.mark.parametrize("usage", [False, True])
async def test_single_completion_with_boolean_usage_option(public_api, usage):
	host, client = public_api
	response = await client.post(
		"/v1/chat/completions",
		json={
			"model": "lazy",
			"messages": [{"role": "user", "content": "hello"}],
			"n": 1,
			"stream": True,
			"stream_options": {"include_usage": usage},
		},
	)
	assert response.status_code == 200
	assert response.text.endswith("data: [DONE]\n\n")
	chunks = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: {")]
	assert any("usage" in chunk for chunk in chunks) is usage
	assert "".join(choice["delta"].get("content", "") for chunk in chunks for choice in chunk["choices"]) == "hello"
	assert len(host.list_agents()) == 1

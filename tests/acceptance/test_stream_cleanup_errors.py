"""Consumer shutdown must expose provider cleanup failures. 消费端关闭必须暴露供应方清理失败。"""

import asyncio

import pytest

from axc_agent_engine.host import AgentModels, EventType, LLMStreamChunk, PluginRegistry, ReActPlugin, create_host
from tests.engine.test_public_agent_api import PublicModel


class CleanupFailureModel(PublicModel):
	async def stream(self, messages, tools=None, **kwargs):
		try:
			yield LLMStreamChunk(content_delta="first")
			await asyncio.Event().wait()
		finally:
			raise RuntimeError("provider stream cleanup failed")


async def test_public_stream_close_reports_provider_cleanup_and_releases_run(tmp_path):
	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	host = create_host(plugin_registry=registry)
	path = tmp_path / "worker.yaml"
	path.write_text("name: worker\nplugins: {react: {enabled: true}}")
	try:
		agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=CleanupFailureModel()))
		stream = agent.stream_run("stream")
		async for event in stream:
			if event.type == EventType.STREAM_DELTA:
				break
		with pytest.raises(RuntimeError, match="provider stream cleanup failed"):
			await stream.aclose()
		await host.unload_agent("worker")
		assert host.find_agent("worker") is None
	finally:
		await host.close()

"""Provider metadata follows one contract through host assembly. 宿主装配只接受一种供应方元数据契约。"""

import pytest

from axc_agent_engine.host import AgentModels, InvalidArgumentError, PluginRegistry, ReActPlugin, create_host
from tests.engine.test_public_agent_api import PublicModel


@pytest.mark.parametrize("invalid_model", [None, 42, lambda: "legacy-model"])
async def test_invalid_model_metadata_fails_before_registration_and_allows_retry(tmp_path, invalid_model):
	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	host = create_host(plugin_registry=registry)
	path = tmp_path / "worker.yaml"
	path.write_text("name: worker\nplugins: {react: {enabled: true}}")
	template = host.load_agent_template(path)
	invalid = PublicModel()
	invalid.model = invalid_model
	try:
		with pytest.raises(InvalidArgumentError, match="LLMProvider.model"):
			await template.instantiate(models=AgentModels(default=invalid))
		assert host.find_agent("worker") is None
		assert invalid.requests == []
		agent = await template.instantiate(models=AgentModels(default=PublicModel()))
		assert await agent.run("ready") == "answer"
	finally:
		await host.close()


async def test_model_metadata_read_error_is_not_hidden(tmp_path):
	failure = TypeError("provider metadata unavailable")

	class BrokenMetadata(PublicModel):
		@property
		def model(self):
			raise failure

	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	host = create_host(plugin_registry=registry)
	path = tmp_path / "worker.yaml"
	path.write_text("name: worker\nplugins: {react: {enabled: true}}")
	try:
		with pytest.raises(TypeError) as caught:
			await host.load_agent_template(path).instantiate(models=AgentModels(default=BrokenMetadata()))
		assert caught.value is failure
		assert host.find_agent("worker") is None
	finally:
		await host.close()


async def test_explicit_empty_sized_fallback_provider_is_used(tmp_path):
	from axc_agent_engine.extensions.errors import RetryableProviderError

	class UnavailableModel(PublicModel):
		async def chat(self, messages, tools=None, **kwargs):
			self.requests.append(messages)
			raise RetryableProviderError("primary temporarily unavailable")

	class EmptyModel(PublicModel):
		def __len__(self):
			return len(self.requests)

	primary, fallback = UnavailableModel(), EmptyModel()
	assert not fallback
	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	host = create_host(plugin_registry=registry)
	path = tmp_path / "worker.yaml"
	path.write_text("name: worker\nplugins: {react: {enabled: true}}")
	try:
		agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=primary, fallback=fallback))
		assert await agent.run("ready") == "answer"
		assert len(primary.requests) == 2
		assert len(fallback.requests) == 1
	finally:
		await host.close()

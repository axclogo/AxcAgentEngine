"""Provider context reaches every model path without entering wire payloads. 各模型路径传递调用上下文，不混入网络参数。"""

from dataclasses import FrozenInstanceError

import pytest

from axc_agent_engine.extensions.model_calls import auxiliary_text
from axc_agent_engine.host import (
	AgentModels,
	InvalidArgumentError,
	LLMConfig,
	LLMMessage,
	LLMResponse,
	LLMStreamChunk,
	ModelCallContext,
	OpenAIClient,
	RateLimitedProvider,
	RunOptions,
	create_host,
)


class PurposeProvider:
	model = "purpose-spy"
	tool_name_mapping = None

	def __init__(self):
		self.contexts = []

	async def chat(self, messages, tools=None, *, context=None, **kwargs):
		self.contexts.append(context)
		return LLMResponse(LLMMessage(content="done"))

	async def stream(self, messages, tools=None, *, context=None, **kwargs):
		self.contexts.append(context)
		yield LLMStreamChunk(content_delta="done")


@pytest.mark.parametrize("stream", [False, True])
async def test_primary_and_auxiliary_context_reaches_injected_provider(tmp_path, auxiliary_services, stream):
	provider = PurposeProvider()
	wrapped = RateLimitedProvider(provider, max_concurrent=1)
	host = create_host()
	path = tmp_path / "agent.yaml"
	path.write_text("name: worker\nruntime: {strategy: react}\n")
	try:
		agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=wrapped))
		assert (
			await agent.run("hello", options=RunOptions(stream=stream, model_options={"context": "forged"})) == "done"
		)
		assert provider.contexts == [ModelCallContext("conversation")]
		assert await auxiliary_text(wrapped, "summarize", purpose="compression") == "done"
		assert provider.contexts[-1] == ModelCallContext("compression")
	finally:
		await host.close()


async def test_context_is_immutable_and_not_an_openai_payload_parameter():
	context = ModelCallContext("memory_extraction")
	with pytest.raises(FrozenInstanceError):
		context.purpose = "other"
	with pytest.raises(InvalidArgumentError):
		ModelCallContext(" ")
	client = OpenAIClient(LLMConfig(model="test", api_key="test-key", base_url="https://example.invalid/v1"))
	try:
		assert "context" not in client._build_payload([], context=context)
	finally:
		await client.close()

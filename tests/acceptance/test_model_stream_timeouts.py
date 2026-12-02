"""Distinguish provider failures from the stream deadline. 区分供应方异常与流等待期限。"""

import asyncio

import pytest
import yaml

from axc_agent_engine.host import (
	AgentModels,
	EventType,
	LLMStreamChunk,
	PluginRegistry,
	PORPlugin,
	ReActPlugin,
	RunOptions,
	create_host,
)


class StreamDeadlineModel:
	model = "stream-deadline-acceptance"
	tool_name_mapping = None

	def __init__(self, *, first_delta=True, provider_error=None):
		self.first_delta = first_delta
		self.provider_error = provider_error
		self.calls = self.closed = 0
		self.finish = False

	async def stream(self, messages, tools=None, **kwargs):
		self.calls += 1
		try:
			if self.finish:
				yield LLMStreamChunk(content_delta="finished")
				return
			if self.first_delta:
				yield LLMStreamChunk(content_delta="partial")
			if self.provider_error is not None:
				raise self.provider_error
			await asyncio.Event().wait()
		finally:
			self.closed += 1


async def compose(tmp_path, model, *, runtime=None, strategy="react"):
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, PORPlugin])
	host = create_host(plugin_registry=registry)
	path = tmp_path / "worker.yaml"
	path.write_text(
		yaml.safe_dump({"name": "worker", "runtime": runtime or {}, "plugins": {strategy: {"enabled": True}}})
	)
	agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
	return host, agent


@pytest.mark.parametrize("first_delta", [False, True])
async def test_provider_timeout_is_not_relabelled_or_retried(tmp_path, first_delta):
	original = TimeoutError("provider upstream deadline")
	model = StreamDeadlineModel(first_delta=first_delta, provider_error=original)
	host, agent = await compose(tmp_path, model)
	try:
		with pytest.raises(TimeoutError) as caught:
			_ = [event async for event in agent.stream_run("work", options=RunOptions(stream_idle_timeout=1))]
		assert caught.value is original
		assert model.calls == model.closed == 1
		model.finish = True
		assert await agent.run("again", options=RunOptions(stream=True)) == "finished"
	finally:
		await host.close()


async def test_actual_stream_idle_timeout_closes_provider_and_rerun_succeeds(tmp_path):
	model = StreamDeadlineModel()
	host, agent = await compose(tmp_path, model)
	try:
		events = [event async for event in agent.stream_run("work", options=RunOptions(stream_idle_timeout=1))]
		assert events[-1].type == EventType.ERROR
		assert "Stream idle timeout (1s)" in events[-1].content
		assert not any(event.type == EventType.DONE for event in events)
		assert model.calls == model.closed == 1
		model.finish = True
		assert await agent.run("again", options=RunOptions(stream=True)) == "finished"
	finally:
		await host.close()


class ClosingProvider(StreamDeadlineModel):
	def __init__(self, action):
		super().__init__()
		self.action = action
		self.cleanup_error = TimeoutError("provider cleanup deadline")

	async def stream(self, messages, tools=None, **kwargs):
		self.calls += 1
		try:
			if self.finish:
				yield LLMStreamChunk(content_delta="finished")
				return
			yield LLMStreamChunk(content_delta="partial")
			try:
				await asyncio.Event().wait()
			except asyncio.CancelledError:
				if self.action == "chunk":
					yield LLMStreamChunk(content_delta="late chunk")
				elif self.action == "timeout":
					raise self.cleanup_error
		finally:
			self.closed += 1


@pytest.mark.parametrize("action", ["end", "chunk"])
async def test_idle_timeout_cannot_become_success_after_provider_handles_cancellation(tmp_path, action):
	model = ClosingProvider(action)
	host, agent = await compose(tmp_path, model)
	try:
		events = [event async for event in agent.stream_run("work", options=RunOptions(stream_idle_timeout=1))]
		assert events[-1].type == EventType.ERROR
		assert "Stream idle timeout (1s)" in events[-1].content
		assert not any(event.type == EventType.DONE or event.content == "late chunk" for event in events)
		assert model.calls == model.closed == 1
		model.finish = True
		assert await agent.run("again", options=RunOptions(stream=True)) == "finished"
	finally:
		await host.close()


async def test_timeout_during_provider_cleanup_keeps_original_error(tmp_path):
	model = ClosingProvider("timeout")
	host, agent = await compose(tmp_path, model)
	try:
		with pytest.raises(TimeoutError) as caught:
			_ = [event async for event in agent.stream_run("work", options=RunOptions(stream_idle_timeout=1))]
		assert caught.value is model.cleanup_error
		assert model.calls == model.closed == 1
		model.finish = True
		assert await agent.run("again", options=RunOptions(stream=True)) == "finished"
	finally:
		await host.close()


@pytest.mark.parametrize("action", ["end", "chunk"])
async def test_normal_consumer_close_does_not_trigger_idle_timeout(tmp_path, action):
	model = ClosingProvider(action)
	host, agent = await compose(tmp_path, model)
	stream = agent.stream_run("work", options=RunOptions(stream_idle_timeout=60))
	try:
		async for event in stream:
			if event.type == EventType.STREAM_DELTA:
				break
		await stream.aclose()
		assert model.calls == model.closed == 1
		model.finish = True
		assert await agent.run("again", options=RunOptions(stream=True)) == "finished"
	finally:
		await host.close()


async def test_total_deadline_preserves_provider_cleanup_timeout(tmp_path):
	model = ClosingProvider("timeout")
	host, agent = await compose(tmp_path, model, runtime={"total_timeout": 1})
	try:
		with pytest.raises(TimeoutError) as caught:
			_ = [event async for event in agent.stream_run("work", options=RunOptions(stream_idle_timeout=60))]
		assert caught.value is model.cleanup_error
		assert model.closed == 1
		model.finish = True
		assert await agent.run("again", options=RunOptions(stream=True)) == "finished"
	finally:
		await host.close()


@pytest.mark.parametrize("action", ["end", "chunk"])
async def test_total_deadline_cannot_become_success_after_provider_handles_cancellation(tmp_path, action):
	model = ClosingProvider(action)
	host, agent = await compose(tmp_path, model, runtime={"total_timeout": 1})
	try:
		events = [event async for event in agent.stream_run("work", options=RunOptions(stream_idle_timeout=60))]
		assert events[-1].type == EventType.ERROR
		assert "总执行超时" in events[-1].content
		assert model.closed == 1
		model.finish = True
		assert await agent.run("again", options=RunOptions(stream=True)) == "finished"
	finally:
		await host.close()


async def test_por_step_deadline_preserves_provider_cleanup_timeout(tmp_path):
	from tests.acceptance.test_por_cleanup_errors import PORCleanupModel

	class StepModel(PORCleanupModel):
		failure = TimeoutError("step provider cleanup deadline")

		async def execute_step(self):
			if not self.pause:
				return "finished"
			try:
				await asyncio.Event().wait()
			finally:
				self.finished += 1
				raise self.failure

	model = StepModel(1)
	host, agent = await compose(tmp_path, model, runtime={"step_timeout": 1, "total_timeout": 60}, strategy="por")
	try:
		with pytest.raises(TimeoutError) as caught:
			_ = [event async for event in agent.stream_run("work", options=RunOptions(stream_idle_timeout=60))]
		assert caught.value is model.failure
		assert model.finished == 1
		model.pause = False
		assert await agent.run("again") == "finished"
	finally:
		await host.close()

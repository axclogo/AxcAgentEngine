"""POR must report cleanup failures through public streams. POR 公开流必须报告清理失败。"""

import asyncio
import json

import pytest

from axc_agent_engine.host import (
	AgentModels,
	EventType,
	LLMMessage,
	LLMResponse,
	LLMStreamChunk,
	PluginRegistry,
	PORPlugin,
	RunOptions,
	create_host,
)


class PORCleanupModel:
	model = "por-cleanup-acceptance"
	tool_name_mapping = None

	def __init__(self, steps, *, cleanup_error=True, ordinary_error=False):
		self.steps = steps
		self.cleanup_error = cleanup_error
		self.ordinary_error = ordinary_error
		self.pause = True
		self.started = self.finished = 0
		self.all_started = asyncio.Event()
		self.errors = []

	async def chat(self, messages, tools=None, **kwargs):
		prompt = messages[-1]["content"]
		if prompt.startswith("请为用户任务创建"):
			content = json.dumps(
				{
					"goal": "Finish",
					"steps": [
						{"step_id": index + 1, "description": f"step {index + 1}", "depends_on": []}
						for index in range(self.steps)
					],
				}
			)
		elif prompt.startswith("评估以下步骤"):
			content = json.dumps({"step_ok": True, "goal_achieved": True, "action": "done"})
		elif prompt.startswith("请根据计划执行结果"):
			content = "finished"
		else:
			content = await self.execute_step()
		return LLMResponse(LLMMessage(content=content))

	async def execute_step(self):
		if self.ordinary_error:
			raise RuntimeError("ordinary POR model failure")
		if not self.pause:
			return "finished"
		self.started += 1
		if self.started == self.steps:
			self.all_started.set()
		try:
			await asyncio.Event().wait()
		finally:
			self.finished += 1
			if self.cleanup_error:
				error = RuntimeError(f"POR cleanup failed {self.finished}")
				self.errors.append(error)
				raise error

	async def stream(self, messages, tools=None, **kwargs):
		response = await self.chat(messages, tools, **kwargs)
		yield LLMStreamChunk(content_delta=response.message.content)


def leaves(error):
	if isinstance(error, BaseExceptionGroup):
		return [leaf for child in error.exceptions for leaf in leaves(child)]
	return [error]


async def start_por(tmp_path, model, stream_llm):
	registry = PluginRegistry()
	registry.register_plugin(PORPlugin)
	host = create_host(plugin_registry=registry)
	path = tmp_path / "worker.yaml"
	path.write_text("name: worker\nplugins: {por: {enabled: true, max_parallel_steps: 2}}")
	agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
	stream = agent.stream_run("work", options=RunOptions(run_id="por", stream=stream_llm))
	async for event in stream:
		if event.type == EventType.STEP_START:
			break
	await asyncio.wait_for(model.all_started.wait(), 2)
	return host, agent, stream


@pytest.mark.parametrize("steps", [1, 2])
@pytest.mark.parametrize("stream_llm", [False, True])
@pytest.mark.parametrize("shutdown", ["consumer", "cancel", "unload"])
async def test_por_shutdown_preserves_each_original_cleanup_failure(tmp_path, steps, stream_llm, shutdown):
	model = PORCleanupModel(steps)
	host, agent, stream = await start_por(tmp_path, model, stream_llm)
	try:
		with pytest.raises((RuntimeError, ExceptionGroup)) as caught:
			if shutdown == "consumer":
				await stream.aclose()
			elif shutdown == "cancel":
				host.cancel_run("por", reason="stop requested")
				_ = [event async for event in stream]
			else:
				await host.unload_agent("worker")
		assert model.finished == steps
		assert set(model.errors) <= set(leaves(caught.value))
		if shutdown != "unload":
			model.pause = False
			assert await agent.run("again") == "finished"
		await host.unload_agent("worker")
		assert host.find_agent("worker") is None
	finally:
		await host.close()


@pytest.mark.parametrize("steps", [1, 2])
@pytest.mark.parametrize("shutdown", ["consumer", "cancel"])
async def test_por_normal_cancellation_and_rerun_remain_successful(tmp_path, steps, shutdown):
	model = PORCleanupModel(steps, cleanup_error=False)
	host, agent, stream = await start_por(tmp_path, model, False)
	try:
		if shutdown == "consumer":
			await stream.aclose()
		else:
			host.cancel_run("por", reason="stop requested")
			events = [event async for event in stream]
			assert events[-1].type == EventType.CANCELLED
		assert model.finished == steps
		model.pause = False
		assert await agent.run("again") == "finished"
	finally:
		await host.close()


@pytest.mark.parametrize("steps", [1, 2])
async def test_por_ordinary_execution_errors_still_become_error_events(tmp_path, steps):
	registry = PluginRegistry()
	registry.register_plugin(PORPlugin)
	host = create_host(plugin_registry=registry)
	path = tmp_path / "worker.yaml"
	path.write_text("name: worker\nplugins: {por: {enabled: true, max_parallel_steps: 2}}")
	try:
		model = PORCleanupModel(steps, ordinary_error=True)
		agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
		events = [event async for event in agent.stream_run("work", options=RunOptions(stream=False))]
		assert events[-1].type == EventType.ERROR
		assert "ordinary POR model failure" in events[-1].content
	finally:
		await host.close()

"""Tests for engine-level concurrency controls."""

import asyncio
import time

import pytest

from axc_agent_engine.adapters.llm.rate_limited import RateLimitedProvider
from axc_agent_engine.adapters.storage.checkpoints import InMemoryCheckpointStore
from axc_agent_engine.extensions.agent import AgentDefinition, AgentResources
from axc_agent_engine.extensions.checkpoint import Checkpoint, CheckpointStatus
from axc_agent_engine.extensions.errors import ExecutionTimeoutError
from axc_agent_engine.extensions.execution import ExecutionServices
from axc_agent_engine.extensions.host import ConcurrencyConfig
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.schema import LLMMessage, LLMResponse, LLMUsage, RuntimeConfig
from tests.host import host_agent, host_engine


class SlowProvider:
	def __init__(self, delay: float = 0.05) -> None:
		self.model = "slow"
		self.tool_name_mapping = None
		self.delay = delay
		self.active = 0
		self.max_active = 0
		self.calls: list[str] = []

	async def chat(self, messages, tools=None, **kwargs):
		self.active += 1
		self.max_active = max(self.max_active, self.active)
		try:
			await asyncio.sleep(self.delay)
			content = messages[-1]["content"]
			self.calls.append(content)
			return LLMResponse(
				message=LLMMessage(role="assistant", content=f"ok:{content}"),
				usage=LLMUsage(input_tokens=1, output_tokens=1),
			)
		finally:
			self.active -= 1

	async def stream(self, messages, tools=None, **kwargs):
		response = await self.chat(messages, tools, **kwargs)
		yield response.message.content

	async def ask(self, prompt, **kwargs):
		return (await self.chat([{"role": "user", "content": prompt}], **kwargs)).message.content

	async def close(self):
		pass


@pytest.mark.asyncio
async def test_same_session_is_serialized_by_default():
	provider = SlowProvider()
	agent = host_agent(
		plugins=[],
		definition=AgentDefinition(name="a", description="", system_prompt="", runtime=RuntimeConfig()),
		models=AgentModels(default=provider, fallback=None),
	)

	start = time.monotonic()
	results = await asyncio.gather(agent.run("one", session_id="s"), agent.run("two", session_id="s"))
	elapsed = time.monotonic() - start

	assert results == ["ok:one", "ok:two"]
	assert provider.max_active == 1
	assert elapsed >= provider.delay * 2


@pytest.mark.asyncio
async def test_different_sessions_can_run_concurrently():
	provider = SlowProvider()
	agent = host_agent(
		plugins=[],
		definition=AgentDefinition(name="a", description="", system_prompt="", runtime=RuntimeConfig()),
		models=AgentModels(default=provider, fallback=None),
	)

	start = time.monotonic()
	results = await asyncio.gather(agent.run("one", session_id="s1"), agent.run("two", session_id="s2"))
	elapsed = time.monotonic() - start

	assert sorted(results) == ["ok:one", "ok:two"]
	assert provider.max_active == 2
	assert elapsed < provider.delay * 1.8


@pytest.mark.asyncio
async def test_agent_concurrency_limit_serializes_different_sessions():
	provider = SlowProvider()
	runtime = RuntimeConfig(concurrency={"max_agent_concurrent_runs": 1})
	agent = host_agent(
		plugins=[],
		definition=AgentDefinition(name="a", description="", system_prompt="", runtime=runtime),
		models=AgentModels(default=provider, fallback=None),
	)

	await asyncio.gather(agent.run("one", session_id="s1"), agent.run("two", session_id="s2"))

	assert provider.max_active == 1


@pytest.mark.asyncio
async def test_agent_concurrency_queue_timeout():
	provider = SlowProvider(delay=0.08)
	runtime = RuntimeConfig(concurrency={"max_agent_concurrent_runs": 1, "queue_timeout": 0.01})
	agent = host_agent(
		plugins=[],
		definition=AgentDefinition(name="a", description="", system_prompt="", runtime=runtime),
		models=AgentModels(default=provider, fallback=None),
	)

	with pytest.raises(ExecutionTimeoutError):
		await asyncio.gather(agent.run("one", session_id="s1"), agent.run("two", session_id="s2"))


@pytest.mark.asyncio
async def test_engine_concurrency_limit_shared_across_agents(tmp_path):
	provider = SlowProvider()
	engine = host_engine(concurrency=ConcurrencyConfig(max_concurrent_runs=1))
	for name in ("a1", "a2"):
		(tmp_path / f"{name}.yaml").write_text(
			f"name: {name}\nsystem_prompt: test\nplugins: {{react: {{enabled: true}}}}\n"
		)
	a1 = await engine.load_agent_template(str(tmp_path / "a1.yaml")).instantiate(models=AgentModels(default=provider))
	a2 = await engine.load_agent_template(str(tmp_path / "a2.yaml")).instantiate(models=AgentModels(default=provider))

	await asyncio.gather(a1.run("one", session_id="s1"), a2.run("two", session_id="s2"))

	assert provider.max_active == 1


@pytest.mark.asyncio
async def test_rate_limited_provider_limits_concurrency():
	provider = SlowProvider()
	wrapped = RateLimitedProvider(provider, max_concurrent=1)

	await asyncio.gather(
		wrapped.chat([{"role": "user", "content": "one"}]),
		wrapped.chat([{"role": "user", "content": "two"}]),
	)

	assert provider.max_active == 1


@pytest.mark.asyncio
async def test_rate_limited_provider_rpm_queue_timeout():
	provider = SlowProvider(delay=0)
	wrapped = RateLimitedProvider(provider, requests_per_minute=1, queue_timeout=0.01)

	await wrapped.chat([{"role": "user", "content": "one"}])
	with pytest.raises(ExecutionTimeoutError):
		await wrapped.chat([{"role": "user", "content": "two"}])


@pytest.mark.asyncio
async def test_resume_stream_uses_session_gate():
	provider = SlowProvider()
	store = InMemoryCheckpointStore()
	for run_id in ("r1", "r2"):
		await store.save_checkpoint(
			Checkpoint(
				run_id=run_id,
				sequence=1,
				kind="round",
				status=CheckpointStatus.INTERRUPTED,
				state={
					"system_prompt": "",
					"current_round": 1,
					"strategy": "por",
					"state_version": 1,
					"messages": [{"role": "user", "content": run_id}],
					"metadata": {"session_id": "s", "agent_name": "a"},
				},
			)
		)
	agent = host_agent(
		plugins=[],
		definition=AgentDefinition(name="a", description="", system_prompt="", runtime=RuntimeConfig(max_rounds=5)),
		models=AgentModels(default=provider, fallback=None),
		resources=AgentResources(services=ExecutionServices(checkpoint_store=store)),
	)

	await asyncio.gather(
		agent.resume_run("r1", options=RunOptions(stream=False)),
		agent.resume_run("r2", options=RunOptions(stream=False)),
	)

	assert provider.max_active == 1


@pytest.mark.parametrize("cancel", [True, False])
async def test_session_wait_failure_releases_outer_slots(tmp_path, mock_llm, cancel):
	path = tmp_path / "slots.yaml"
	path.write_text(
		"name: test\nruntime:\n  concurrency: {max_agent_concurrent_runs: 1, queue_timeout: 0.03}\n"
		"plugins: {react: {enabled: true}}\n"
	)
	engine = host_engine(concurrency=ConcurrencyConfig(max_concurrent_runs=1, queue_timeout=0.1))
	agent = await engine.load_agent_template(str(path)).instantiate(models=AgentModels(default=mock_llm))
	try:
		async with agent._session_gate.slot("busy"):
			waiter = asyncio.create_task(agent.run("waiting", session_id="busy"))
			if cancel:
				async with asyncio.timeout(1):
					while agent._session_gate._entries["busy"].ref_count != 2:
						await asyncio.sleep(0)
				waiter.cancel()
			with pytest.raises(asyncio.CancelledError if cancel else ExecutionTimeoutError):
				await waiter
			assert await asyncio.wait_for(agent.run("independent", session_id="other"), 1) == "hello"
	finally:
		await engine.close()


async def test_named_run_waits_for_reset_storage_to_finish():
	from axc_agent_engine.plugins.runtime.agent_runtime.runtime.concurrency import SessionExecutionGate

	gate = SessionExecutionGate(max_per_session=0)
	attempted, entered = asyncio.Event(), asyncio.Event()

	async def run():
		attempted.set()
		async with gate.slot("same"):
			entered.set()

	async with asyncio.timeout(2):
		async with gate.reset("same"):
			task = asyncio.create_task(run())
			await attempted.wait()
			assert not entered.is_set()
		await task
	assert entered.is_set()


from axc_agent_engine.extensions.run_request import RunOptions

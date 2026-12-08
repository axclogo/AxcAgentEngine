"""The engine owns interaction termination across every exit path. 引擎负责各退出路径的交互终结。"""

import asyncio
from dataclasses import replace

import pytest

from axc_agent_engine.extensions.agent import AgentDefinition
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.interaction import InteractionChannel, InteractionRequestClosedError
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.run_request import RunOptions
from axc_agent_engine.extensions.schema import RuntimeConfig
from axc_agent_engine.plugins.runtime.task_runtime.contracts import TASKS
from tests.engine.test_engine_task_lifecycle import SequenceLLMProvider, _response
from tests.host import host_agent
from tests.manifests import behavior_manifest


@pytest.mark.parametrize("exit_kind", ["finish", "cancel", "error"])
async def test_agent_closes_outstanding_requests_and_then_channel(exit_kind):
	pending = []
	entered = asyncio.Event()

	class Requests(BasePlugin):
		category = "capability"
		manifest = behavior_manifest("requests")

		async def on_execution_start(self, ctx):
			channel = ctx.runtime.interaction_channel
			pending.extend(
				asyncio.create_task(channel.request_interaction("question", {"question": str(i)}, 10)) for i in range(2)
			)
			await asyncio.sleep(0)

	class Model(SequenceLLMProvider):
		async def chat(self, *args, **kwargs):
			entered.set()
			if exit_kind == "cancel":
				await asyncio.Event().wait()
			if exit_kind == "error":
				raise ValueError("model failure")
			return _response("done")

	channel = InteractionChannel()
	agent = host_agent(
		plugins=[Requests()],
		definition=AgentDefinition(name="worker", description="", system_prompt="", runtime=RuntimeConfig()),
		models=AgentModels(default=Model([]), fallback=None),
	)
	operation = asyncio.create_task(agent.run("go", options=RunOptions(interaction_channel=channel)))
	requests = [await anext(channel), await anext(channel)]
	await entered.wait()
	if exit_kind == "cancel":
		operation.cancel()
	result = (await asyncio.gather(operation, return_exceptions=True))[0]
	assert (
		isinstance(result, asyncio.CancelledError if exit_kind == "cancel" else ValueError)
		if exit_kind != "finish"
		else result == "done"
	)
	reason = "run_cancelled" if exit_kind == "cancel" else "run_finished"
	assert [item async for item in channel] == [
		*({"type": "request_closed", "request_id": item["request_id"], "reason": reason} for item in requests),
		{"type": "run_closed"},
	]
	assert all(
		isinstance(item, InteractionRequestClosedError)
		for item in await asyncio.gather(*pending, return_exceptions=True)
	)


async def test_input_failure_still_closes_channel(monkeypatch):
	async def fail(*args):
		raise ValueError("input failure")

	agent = host_agent(
		plugins=[],
		definition=AgentDefinition(name="worker", description="", system_prompt="", runtime=RuntimeConfig()),
		models=AgentModels(default=SequenceLLMProvider([_response("done")]), fallback=None),
	)
	monkeypatch.setattr(agent, "_process_input", fail)
	channel = InteractionChannel()
	with pytest.raises(ValueError, match="input failure"):
		await agent.run("go", options=RunOptions(interaction_channel=channel))
	assert [item async for item in channel] == [{"type": "run_closed"}]


async def test_early_stream_close_terminates_pending_question():
	pending = []

	class Questions(BasePlugin):
		category = "capability"
		manifest = behavior_manifest("questions")

		async def on_execution_start(self, ctx):
			pending.append(
				asyncio.create_task(
					ctx.runtime.interaction_channel.request_interaction("question", {"question": "pending"}, 10)
				)
			)
			await asyncio.sleep(0)

	channel = InteractionChannel()
	agent = host_agent(
		plugins=[Questions()],
		definition=AgentDefinition(name="worker", description="", system_prompt="", runtime=RuntimeConfig()),
		models=AgentModels(default=SequenceLLMProvider([_response("done")]), fallback=None),
	)
	stream = agent.stream_run("go", options=RunOptions(interaction_channel=channel))
	while not pending:
		await anext(stream)
	question = await anext(channel)
	await stream.aclose()
	assert [item async for item in channel] == [
		{"type": "request_closed", "request_id": question["request_id"], "reason": "run_cancelled"},
		{"type": "run_closed"},
	]
	assert isinstance((await asyncio.gather(*pending, return_exceptions=True))[0], InteractionRequestClosedError)


async def test_completed_resume_closes_fresh_channel_without_rerunning_model(tmp_path):
	from axc_agent_engine.adapters.storage.checkpoints import InMemoryCheckpointStore
	from tests.engine.test_live_input import PausedModel, collect, host

	model = PausedModel()
	model.release.set()
	async with host(tmp_path, {"react": {"enabled": True}}, model, InMemoryCheckpointStore()) as (_, agent):
		first, resumed = InteractionChannel(), InteractionChannel()
		result = await collect(agent.stream_run("go", options=RunOptions(run_id="r", interaction_channel=first)))
		replay = await collect(agent.stream_resume_run("r", options=RunOptions(interaction_channel=resumed)))
		assert replay[-1].content == result[-1].content
		assert len(model.requests) == 1
		for channel in (first, resumed):
			assert [item async for item in channel] == [{"type": "run_closed"}]


async def test_task_run_identity_includes_root_across_multiple_delegations(service, tmp_path):
	from axc_agent_engine.plugins.runtime.task_runtime.verification import VerifierRegistry
	from tests.tasks.test_information_flow import load_model, make_engine, models, verify, work
	from tests.tasks.test_runtime import resources

	identities, channels = [], []

	def options(identity):
		identities.append(identity)
		channel = InteractionChannel()
		channels.append(channel)
		return RunOptions(interaction_channel=channel)

	verifiers = VerifierRegistry()
	verifiers.register_verifier(
		"test_verifier", verify, description="Check count and state", rule_schema={"type": "object"}
	)
	engine = make_engine(replace(resources(service.store), run_options=options, verifiers=verifiers))
	for name, model in models().items():
		await load_model(engine, tmp_path / f"{name}.yaml", name, model)
	try:
		await engine.capabilities.require(TASKS).submit_task(work("lead"), "root")
		assert (await engine.capabilities.require(TASKS).execute_task("lead")).status == "accepted"
		assert {item.task_id for item in identities} == {"lead", "planner", "coder", "auditor"}
		assert all(item.root_task_id == "lead" for item in identities)
		for channel in channels:
			assert [item async for item in channel] == [{"type": "run_closed"}]
	finally:
		await engine.close()

"""Public Agent journeys with durable storage and real side effects. 使用公开入口、持久存储和真实副作用验收 Agent。"""

import asyncio
import json
from copy import deepcopy
from hashlib import sha256

import pytest
import yaml

from axc_agent_engine.bundles.default import create_host
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.checkpoint import Checkpoint
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.extensions.errors import NotFoundError
from axc_agent_engine.extensions.events import EventType
from axc_agent_engine.extensions.host import HostServices
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.schema import LLMMessage, LLMResponse, LLMStreamChunk, ToolDefinition
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.kernel import Plugin, ServiceKey, parse_manifest
from axc_agent_engine.plugins.general.reasoning.por.plugin import PORPlugin
from axc_agent_engine.plugins.general.reasoning.react.plugin import ReActPlugin
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry


def path_for(root, identity):
	return root / f"{sha256(identity.encode()).hexdigest()}.json"


def atomic_json(path, value):
	staged = path.with_suffix(".tmp")
	staged.write_text(json.dumps(value, ensure_ascii=False))
	staged.replace(path)


class DiskCheckpoints:
	def __init__(self, root):
		self.root = root
		root.mkdir(exist_ok=True)

	async def save_checkpoint(self, checkpoint):
		items = await self.list_checkpoints(checkpoint.run_id)
		items.append(checkpoint)
		atomic_json(path_for(self.root, checkpoint.run_id), [item.to_dict() for item in items])

	async def list_checkpoints(self, run_id):
		path = path_for(self.root, run_id)
		return [Checkpoint.from_dict(item) for item in json.loads(path.read_text())] if path.exists() else []

	async def find_latest_checkpoint(self, run_id):
		items = await self.list_checkpoints(run_id)
		return max(items, key=lambda item: item.sequence) if items else None

	async def get_latest_checkpoint(self, run_id):
		checkpoint = await self.find_latest_checkpoint(run_id)
		if checkpoint is None:
			raise NotFoundError(f"Checkpoint run not found: {run_id}")
		return checkpoint

	async def list_runs(self, status=None, kind=None):
		results = []
		for path in self.root.glob("*.json"):
			latest = max(json.loads(path.read_text()), key=lambda item: item["sequence"])
			if (status is None or latest["status"] == status) and (kind is None or latest["kind"] == kind):
				results.append(latest["run_id"])
		return results

	async def delete_run(self, run_id):
		path_for(self.root, run_id).unlink(missing_ok=True)


class DiskMessages:
	def __init__(self, root):
		self.root = root
		root.mkdir(exist_ok=True)

	async def save(self, scope_id, session_id, messages):
		atomic_json(path_for(self.root, f"{scope_id}:{session_id}"), {"scope": scope_id, "messages": messages})

	async def load(self, scope_id, session_id):
		path = path_for(self.root, f"{scope_id}:{session_id}")
		return json.loads(path.read_text())["messages"] if path.exists() else []

	async def delete(self, scope_id, session_id):
		path_for(self.root, f"{scope_id}:{session_id}").unlink(missing_ok=True)

	async def clear(self, scope_id):
		for path in self.root.glob("*.json"):
			if json.loads(path.read_text())["scope"] == scope_id:
				path.unlink()


class Journal:
	def __init__(self, path, *, hold_write=False):
		self.path = path
		self.hold_write = hold_write
		self.written, self.release, self.finished = asyncio.Event(), asyncio.Event(), asyncio.Event()
		self.closed_agents = []

	async def append(self, record):
		with self.path.open("a") as target:
			target.write(json.dumps(record) + "\n")
		self.written.set()
		try:
			if self.hold_write:
				await self.release.wait()
			return record
		finally:
			self.finished.set()

	def records(self):
		return [json.loads(line) for line in self.path.read_text().splitlines()] if self.path.exists() else []


JOURNAL = ServiceKey[Journal]("acceptance.journal", Journal)


def manifest(name, *, entrypoint="behavior", provides=(), requires=()):
	return parse_manifest(
		{
			"schema_version": 1,
			"id": name,
			"name": name,
			"name_en": name,
			"description": "用于公开生命周期旅程的外部日志集成。",
			"description_en": "External journal integration used by the public lifecycle journey.",
			"version": "1.0.0",
			"entrypoints": {
				entrypoint: {
					"id": name,
					"dependencies": [],
					"provides": [key.name for key in provides],
					"requires": [key.name for key in requires],
				}
			},
		},
		entrypoint,
	)


class JournalPlugin(BasePlugin):
	category = "capability"
	manifest = manifest("external_journal", requires=(JOURNAL,))
	services = (JOURNAL,)
	config_schema = config_schema([])
	tool_declarations = (
		ToolDeclaration(
			"append_record",
			"追加记录",
			"Append record",
			"journal_write",
			"moderate",
			description="Append a journal record.",
			parameters={"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
			invocation="agent",
			availability=None,
		),
	)
	capability_declarations = (CapabilityDeclaration("journal_write", "moderate"),)

	def initialize(self, config, ctx):
		super().initialize(config, ctx)
		self.journal = ctx.capabilities.require(JOURNAL)
		self.actor = ctx.agent_info.name

	def get_tools(self):
		from axc_agent_engine.extensions.schema import ToolExecution

		return [
			ToolDefinition.from_declaration(
				self.tool_declarations[0], ToolExecution(execute=self.append, is_read_only=False)
			)
		]

	async def append(self, args, context):
		record = {"agent": self.actor, "text": args["text"], "call_id": context["tool_call_id"]}
		return ToolOutput.json_output(await self.journal.append(record))

	async def close(self):
		self.journal.closed_agents.append(self.actor)


class ControlledModel:
	model = "lifecycle-acceptance"
	tool_name_mapping = None

	def __init__(self, write=None, *, pause=False):
		self.write = write
		self.pause = pause
		self.entered, self.release, self.finished = asyncio.Event(), asyncio.Event(), asyncio.Event()
		self.requests = []
		self.closed = False

	async def chat(self, messages, tools=None, **options):
		self.requests.append(deepcopy(messages))
		prompt = messages[-1]["content"]
		if prompt.startswith("评估以下步骤的执行结果。"):
			return LLMResponse(
				LLMMessage(content=json.dumps({"step_ok": True, "goal_achieved": True, "action": "done"}))
			)
		if not tools and not prompt.startswith("请根据计划执行结果"):
			return LLMResponse(
				LLMMessage(
					content=json.dumps(
						{
							"goal": "Finish the requested journal operation",
							"steps": [
								{
									"step_id": 1,
									"description": "Execute the requested journal operation",
									"depends_on": [],
								},
							],
						}
					)
				)
			)
		if tools and self.write is not None:
			text, self.write = self.write, None
			return LLMResponse(
				LLMMessage(
					tool_calls=[
						{
							"id": f"write-{text}",
							"type": "function",
							"function": {
								"name": "append_record",
								"arguments": json.dumps({"text": text}),
							},
						}
					]
				)
			)
		if tools and self.pause:
			self.entered.set()
			try:
				await self.release.wait()
			finally:
				self.finished.set()
			self.pause = False
		return LLMResponse(LLMMessage(content="Completed journal operation"))

	async def stream(self, messages, tools=None, **options):
		response = await self.chat(messages, tools=tools, **options)
		for call in response.message.tool_calls:
			yield LLMStreamChunk(tool_call_delta={"index": 0, **call})
		if response.message.content:
			yield LLMStreamChunk(content_delta=response.message.content)

	async def ask(self, prompt, **options):
		return (await self.chat([{"role": "user", "content": prompt}], **options)).message.content

	async def close(self):
		self.closed = True


def compose(folder, journal):
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, PORPlugin, JournalPlugin])
	provider = Plugin(
		manifest("journal_service", entrypoint="runtime", provides=(JOURNAL,)),
		lambda scope: scope.provide(JOURNAL, journal),
		services=(JOURNAL,),
	)
	return create_host(
		plugin_registry=registry,
		runtime_plugins=(provider,),
		services=HostServices(
			message_store=DiskMessages(folder / "messages"), checkpoint_store=DiskCheckpoints(folder / "checkpoints")
		),
	)


async def load_agent(host, folder, model, *, name="worker", strategy="react"):
	path = folder / f"{name}.yaml"
	path.write_text(
		yaml.safe_dump(
			{
				"name": name,
				"runtime": {"allowed_capabilities": ["journal_write"]},
				"plugins": {strategy: {"enabled": True}, "external_journal": {"enabled": True}},
			}
		)
	)
	return await host.load_agent_template(str(path)).instantiate(models=AgentModels(default=model))


async def collect(stream):
	return [event async for event in stream]


@pytest.mark.parametrize("strategy", ["react", "por"])
async def test_write_followup_close_rebuild_resume_and_run_again(tmp_path, strategy):
	journal = Journal(tmp_path / "journal.jsonl")
	model = ControlledModel("first-write", pause=True)
	host = compose(tmp_path, journal)
	try:
		agent = await load_agent(host, tmp_path, model, strategy=strategy)
		pending = asyncio.create_task(
			collect(
				agent.stream_run(
					"private-first-request", session_id="work", options=RunOptions(run_id="first", stream=False)
				)
			)
		)
		await asyncio.wait_for(model.entered.wait(), 2)
		assert journal.records() == [{"agent": "worker", "text": "first-write", "call_id": "write-first-write"}]
		assert await agent.send_message("first", "followup-needed", message_id="extra", session_id="work") == "accepted"
		model.release.set()
		events = await asyncio.wait_for(pending, 3)
		assert events[-1].type == EventType.DONE, events[-1]
		assert events[-1].metadata["processed_message_ids"] == ["extra"]
		assert len(journal.records()) == 1
		assert "followup-needed" in json.dumps(model.requests)
		assert (
			await agent.send_message("first", "followup-needed", message_id="extra", session_id="work") == "processed"
		)
	finally:
		await host.close()
	assert journal.closed_agents == ["worker"] and not model.closed
	resumed_model = ControlledModel("second-write")
	rebuilt = compose(tmp_path, journal)
	try:
		agent = await load_agent(rebuilt, tmp_path, resumed_model, strategy=strategy)
		assert await agent.resume_run("first") == events[-1].content
		assert resumed_model.requests == [] and len(journal.records()) == 1
		await agent.run("private-second-request", session_id="work", options=RunOptions(stream=False))
		assert [record["text"] for record in journal.records()] == ["first-write", "second-write"]
		assert "private-first-request" in json.dumps(resumed_model.requests)
	finally:
		await rebuilt.close()
	assert journal.closed_agents == ["worker", "worker"] and not resumed_model.closed


@pytest.mark.parametrize("strategy", ["react", "por"])
@pytest.mark.parametrize("resume_input", [None, "also-report-the-confirmed-write"])
async def test_cancel_after_known_write_rebuilds_without_replaying_tool(tmp_path, strategy, resume_input):
	journal = Journal(tmp_path / "journal.jsonl")
	model = ControlledModel("saved-write", pause=True)
	host = compose(tmp_path, journal)
	try:
		agent = await load_agent(host, tmp_path, model, strategy=strategy)
		pending = asyncio.create_task(
			collect(
				agent.stream_run(
					"cancel-after-tool", session_id="work", options=RunOptions(run_id="cancelled", stream=False)
				)
			)
		)
		await asyncio.wait_for(model.entered.wait(), 2)
		assert host.cancel_run("cancelled", reason="cancelled")
		events = await asyncio.wait_for(pending, 3)
		assert events[-1].type == EventType.CANCELLED, events[-1]
		assert model.finished.is_set() and len(journal.records()) == 1
	finally:
		await host.close()
	rebuilt = compose(tmp_path, journal)
	try:
		model = ControlledModel()
		agent = await load_agent(rebuilt, tmp_path, model, strategy=strategy)
		events = await collect(agent.stream_resume_run("cancelled", resume_input, options=RunOptions(stream=False)))
		assert events[-1].type == EventType.DONE, events[-1]
		assert len(journal.records()) == 1
		assert "saved-write" in json.dumps(model.requests)
		if strategy == "por":
			assert model.requests[0][-1]["role"] == "tool"
	finally:
		await rebuilt.close()


@pytest.mark.parametrize("strategy", ["react", "por"])
async def test_cancel_unknown_external_write_never_replays_it(tmp_path, strategy):
	journal = Journal(tmp_path / "journal.jsonl", hold_write=True)
	host = compose(tmp_path, journal)
	try:
		agent = await load_agent(host, tmp_path, ControlledModel("uncertain-write"), strategy=strategy)
		pending = asyncio.create_task(collect(agent.stream_run("write", options=RunOptions(run_id="uncertain"))))
		await asyncio.wait_for(journal.written.wait(), 2)
		assert host.cancel_run("uncertain", reason="cancelled")
		events = await asyncio.wait_for(pending, 3)
		assert events[-1].type == EventType.CANCELLED
		assert journal.finished.is_set() and len(journal.records()) == 1
	finally:
		await host.close()
	rebuilt = compose(tmp_path, journal)
	try:
		model = ControlledModel("must-not-replay")
		agent = await load_agent(rebuilt, tmp_path, model, strategy=strategy)
		with pytest.raises(HostActionRequiredError, match="requires reconciliation"):
			await agent.resume_run("uncertain")
		assert model.requests == [] and len(journal.records()) == 1
	finally:
		await rebuilt.close()


@pytest.mark.parametrize("strategy", ["react", "por"])
async def test_consumer_closes_stream_then_resumes_and_uses_same_session(tmp_path, strategy):
	journal = Journal(tmp_path / "journal.jsonl")
	model = ControlledModel()
	host = compose(tmp_path, journal)
	try:
		agent = await load_agent(host, tmp_path, model, strategy=strategy)
		stream = agent.stream_run("abandoned-view", session_id="same", options=RunOptions(run_id="abandoned"))
		assert (await anext(stream)).type not in {EventType.ERROR, EventType.DONE, EventType.CANCELLED}
		await stream.aclose()
		checkpoint = await DiskCheckpoints(tmp_path / "checkpoints").find_latest_checkpoint("abandoned")
		assert checkpoint.status == "interrupted"
		with pytest.raises(NotFoundError, match="abandoned"):
			host.cancel_run("abandoned", reason="cancelled")
		events = await asyncio.wait_for(collect(agent.stream_resume_run("abandoned")), 3)
		assert events[-1].type == EventType.DONE, events[-1]
		model.write = "after-resume"
		assert await asyncio.wait_for(agent.run("continue", session_id="same"), 3)
		assert [record["text"] for record in journal.records()] == ["after-resume"]
	finally:
		await host.close()


async def test_agents_share_provider_but_isolate_sessions_and_unload(tmp_path):
	journal = Journal(tmp_path / "journal.jsonl")
	alpha_model, beta_model = ControlledModel("alpha-write"), ControlledModel("beta-write")
	host = compose(tmp_path, journal)
	try:
		alpha = await load_agent(host, tmp_path, alpha_model, name="alpha")
		beta = await load_agent(host, tmp_path, beta_model, name="beta", strategy="por")
		await asyncio.gather(
			alpha.run("alpha-secret", session_id="shared-name"), beta.run("beta-secret", session_id="shared-name")
		)
		assert {record["agent"] for record in journal.records()} == {"alpha", "beta"}
		assert "beta-secret" not in json.dumps(alpha_model.requests)
		assert "alpha-secret" not in json.dumps(beta_model.requests)
		await host.unload_agent("alpha")
		assert journal.closed_agents == ["alpha"]
		beta_model.write = "beta-after-unload"
		assert await beta.run("continue-beta", session_id="shared-name")
		assert len(journal.records()) == 3 and not beta_model.closed
	finally:
		await host.close()
	assert sorted(journal.closed_agents) == ["alpha", "beta"]
	rebuilt = compose(tmp_path, journal)
	try:
		alpha_model, beta_model = ControlledModel(), ControlledModel()
		alpha = await load_agent(rebuilt, tmp_path, alpha_model, name="alpha")
		beta = await load_agent(rebuilt, tmp_path, beta_model, name="beta", strategy="por")
		await asyncio.gather(
			alpha.run("restore-alpha", session_id="shared-name"), beta.run("restore-beta", session_id="shared-name")
		)
		assert "alpha-secret" in json.dumps(alpha_model.requests)
		assert "beta-secret" not in json.dumps(alpha_model.requests)
		assert "beta-secret" in json.dumps(beta_model.requests)
		assert "alpha-secret" not in json.dumps(beta_model.requests)
		assert len(journal.records()) == 3
	finally:
		await rebuilt.close()


class ParallelModel(ControlledModel):
	def __init__(self, *, pause=False, pause_steps=(1, 2)):
		super().__init__(pause=pause)
		self.pause_steps = set(pause_steps)
		self.paused_steps = set()
		self.finished_steps = set()

	async def chat(self, messages, tools=None, **options):
		prompt = messages[-1]["content"]
		if not tools and "report-confirmed-records" in prompt:
			self.requests.append(deepcopy(messages))
			return LLMResponse(
				LLMMessage(
					content=json.dumps(
						{
							"goal": "Report confirmed records",
							"steps": [{"step_id": 1, "description": "Report confirmed records", "depends_on": []}],
						}
					)
				)
			)
		if not tools and not prompt.startswith(("评估以下步骤的执行结果。", "请根据计划执行结果")):
			self.requests.append(deepcopy(messages))
			return LLMResponse(
				LLMMessage(
					content=json.dumps(
						{
							"goal": "Append two independent journal records",
							"steps": [
								{"step_id": i, "description": f"Append record {i}", "depends_on": []} for i in (1, 2)
							],
						}
					)
				)
			)
		if tools:
			self.requests.append(deepcopy(messages))
			if "Report confirmed records" in prompt:
				return LLMResponse(LLMMessage(content="Both records were already confirmed; no further writes."))
			step = next(i for i in (1, 2) if any(f"当前步骤 {i}:" in (m.get("content") or "") for m in messages))
			if not any(message["role"] == "tool" for message in messages):
				return LLMResponse(
					LLMMessage(
						tool_calls=[
							{
								"id": f"parallel-{step}",
								"type": "function",
								"function": {
									"name": "append_record",
									"arguments": json.dumps({"text": f"record-{step}"}),
								},
							}
						]
					)
				)
			if self.pause and step in self.pause_steps:
				self.paused_steps.add(step)
				if self.paused_steps == self.pause_steps:
					self.entered.set()
				try:
					await self.release.wait()
				finally:
					self.finished_steps.add(step)
			return LLMResponse(LLMMessage(content=f"Record {step} saved"))
		return await super().chat(messages, tools=tools, **options)


@pytest.mark.parametrize("pause_steps", [(1, 2), (2,)])
@pytest.mark.parametrize("resume_input", [None, "report-confirmed-records"])
async def test_parallel_por_cancel_after_confirmed_writes_rebuilds_without_replay(tmp_path, pause_steps, resume_input):
	journal = Journal(tmp_path / "journal.jsonl")
	model = ParallelModel(pause=True, pause_steps=pause_steps)
	host = compose(tmp_path, journal)
	try:
		agent = await load_agent(host, tmp_path, model, strategy="por")
		merged = asyncio.Event()

		async def consume():
			events = []
			async for event in agent.stream_run("write-two", options=RunOptions(run_id="parallel")):
				events.append(event)
				if event.type == EventType.STEP_COMPLETED and event.step_id == 1:
					merged.set()
			return events

		pending = asyncio.create_task(consume())
		await asyncio.wait_for(model.entered.wait(), 2)
		if pause_steps == (2,):
			await asyncio.wait_for(merged.wait(), 2)
		assert len(journal.records()) == 2
		assert host.cancel_run("parallel", reason="cancelled")
		events = await asyncio.wait_for(pending, 3)
		assert events[-1].type == EventType.CANCELLED
		assert model.finished_steps == set(pause_steps)
	finally:
		await host.close()
	rebuilt = compose(tmp_path, journal)
	try:
		model = ParallelModel()
		agent = await load_agent(rebuilt, tmp_path, model, strategy="por")
		events = await collect(agent.stream_resume_run("parallel", resume_input))
		assert events[-1].type == EventType.DONE, events[-1]
		assert len(journal.records()) == 2
		assert set(pause_steps).issubset({event.step_id for event in events if event.type == EventType.STEP_COMPLETED})
	finally:
		await rebuilt.close()


class PendingSecondRecord(Journal):
	def __init__(self, path):
		super().__init__(path)
		self.second_pending = asyncio.Event()
		self.second_stopped = asyncio.Event()

	async def append(self, record):
		result = await super().append(record)
		if record["text"] == "record-2":
			self.second_pending.set()
			try:
				await self.release.wait()
			finally:
				self.second_stopped.set()
		return result


async def test_parallel_known_receipt_does_not_clear_another_unknown_write(tmp_path):
	journal = PendingSecondRecord(tmp_path / "journal.jsonl")
	model = ParallelModel(pause=True, pause_steps=(1,))
	host = compose(tmp_path, journal)
	try:
		agent = await load_agent(host, tmp_path, model, strategy="por")
		pending = asyncio.create_task(collect(agent.stream_run("write-two", options=RunOptions(run_id="mixed"))))
		await asyncio.wait_for(asyncio.gather(model.entered.wait(), journal.second_pending.wait()), 2)
		assert host.cancel_run("mixed", reason="cancelled")
		assert (await asyncio.wait_for(pending, 3))[-1].type == EventType.CANCELLED
		assert model.finished_steps == {1} and journal.second_stopped.is_set()
	finally:
		await host.close()
	checkpoint = await DiskCheckpoints(tmp_path / "checkpoints").find_latest_checkpoint("mixed")
	assert set(checkpoint.state["unsettled_writes"]) == {"parallel-2"}
	assert set(checkpoint.state["strategy_state"]["step_continuations"]) == {"1"}
	rebuilt = compose(tmp_path, journal)
	try:
		model = ParallelModel()
		agent = await load_agent(rebuilt, tmp_path, model, strategy="por")
		with pytest.raises(HostActionRequiredError, match="requires reconciliation"):
			await agent.resume_run("mixed")
		assert model.requests == [] and len(journal.records()) == 2
	finally:
		await rebuilt.close()


from axc_agent_engine.extensions.errors import HostActionRequiredError
from axc_agent_engine.extensions.run_request import RunOptions

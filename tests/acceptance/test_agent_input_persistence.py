"""Input normalization and durable history through the host facade. 通过宿主门面验证输入处理和持久历史。"""

from copy import deepcopy
from dataclasses import replace

import pytest
import yaml

from axc_agent_engine.host import (
	AgentModels,
	CompressPlugin,
	HostServices,
	InMemoryCheckpointStore,
	InputProviderResult,
	InvalidArgumentError,
	LLMMessage,
	LLMResponse,
	LLMStreamChunk,
	PluginRegistry,
	ReActPlugin,
	RunOptions,
	StateConflictError,
	create_host,
)
from tests.acceptance.test_agent_lifecycle import DiskMessages


class RecordingModel:
	model = "input-history-acceptance"
	tool_name_mapping = None

	def __init__(self):
		self.requests = []

	async def chat(self, messages, tools=None, **kwargs):
		self.requests.append(deepcopy(messages))
		return LLMResponse(LLMMessage(content="answer"))

	async def stream(self, messages, tools=None, **kwargs):
		response = await self.chat(messages, tools, **kwargs)
		yield LLMStreamChunk(content_delta=response.message.content, finish_reason="stop")


class SelectedInput:
	def __init__(self, messages):
		self.messages = messages

	async def process(self, messages, context):
		return InputProviderResult(messages=self.messages)


class InterruptibleDiskMessages(DiskMessages):
	fail = False

	async def save(self, scope_id, session_id, messages):
		if self.fail:
			raise OSError("message disk unavailable")
		await super().save(scope_id, session_id, messages)


def compose(tmp_path, services, *, compress=None, system_prompt=""):
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, CompressPlugin])
	plugins = {"react": {"enabled": True}}
	if compress is not None:
		plugins["compress"] = {"enabled": True, **compress}
	path = tmp_path / "agent.yaml"
	path.write_text(yaml.safe_dump({"name": "worker", "plugins": plugins, "system_prompt": system_prompt}))
	host = create_host(plugin_registry=registry, services=services)
	return host, host.load_agent_template(path)


@pytest.mark.parametrize("stream", [False, True])
async def test_empty_processed_input_never_resurrects_original(tmp_path, stream):
	provider = SelectedInput([])
	host, template = compose(tmp_path, HostServices(input_provider=provider))
	model = RecordingModel()
	try:
		agent = await template.instantiate(models=AgentModels(default=model))
		with pytest.raises(InvalidArgumentError, match="Input provider produced no messages"):
			await agent.run("SECRET ORIGINAL INPUT", session_id="s", options=RunOptions(stream=stream))
		assert model.requests == []
		assert await agent.find_session("s") is None
		provider.messages = [{"role": "user", "content": "redacted"}]
		assert await agent.run("SECRET ORIGINAL INPUT", session_id="s", options=RunOptions(stream=stream)) == "answer"
		assert model.requests[-1] == [{"role": "user", "content": "redacted"}]
		assert "SECRET" not in str((await agent.get_session("s")).messages)
	finally:
		await host.close()


@pytest.mark.parametrize("role", ["system", "developer"])
@pytest.mark.parametrize("system_prompt", ["", "Configured host instruction"])
async def test_instruction_survives_recent_window_compaction_and_restart(tmp_path, role, system_prompt):
	store = DiskMessages(tmp_path / "messages")
	config = {"recent_window": {"rounds": 1}, "summary": {"after_rounds": 2}, "recall": {"enabled": False}}
	host, template = compose(tmp_path, HostServices(message_store=store), compress=config, system_prompt=system_prompt)
	model = RecordingModel()
	instruction = {"role": role, "content": "Preserve this instruction across every round"}
	try:
		agent = await template.instantiate(models=AgentModels(default=model, utility=RecordingModel()))
		await agent.run([LLMMessage(**instruction), LLMMessage(role="user", content="first")], session_id="s")
		for text in ("second", "third"):
			await agent.run(text, session_id="s")
			assert instruction in model.requests[-1]
			if system_prompt:
				assert model.requests[-1][0] == {"role": "system", "content": system_prompt}
				assert sum(message.get("content") == system_prompt for message in model.requests[-1]) == 1
		assert (await agent.get_compaction_state("s")).rounds_covered == 2
		await host.unload_agent("worker")
		agent = await template.instantiate(models=AgentModels(default=model, utility=RecordingModel()))
		await agent.run("after restart", session_id="s")
		assert instruction in model.requests[-1]
	finally:
		await host.close()


@pytest.mark.parametrize("stream", [False, True])
async def test_failed_message_commit_leaves_cache_and_disk_consistent(tmp_path, stream):
	store = InterruptibleDiskMessages(tmp_path / "messages")
	host, template = compose(tmp_path, HostServices(message_store=store))
	model = RecordingModel()
	try:
		agent = await template.instantiate(models=AgentModels(default=model))
		await agent.run("committed", session_id="s", options=RunOptions(stream=stream))
		before = deepcopy((await agent.get_session("s")).messages)
		disk_before = {path.name: path.read_bytes() for path in store.root.iterdir()}
		store.fail = True
		with pytest.raises(OSError, match="message disk unavailable"):
			await agent.run("failed commit", session_id="s", options=RunOptions(stream=stream))
		assert (await agent.get_session("s")).messages == before
		assert {path.name: path.read_bytes() for path in store.root.iterdir()} == disk_before
		store.fail = False
		await agent.run("next", session_id="s", options=RunOptions(stream=stream))
		assert "failed commit" not in str(model.requests[-1])
		committed = deepcopy((await agent.get_session("s")).messages)
		await host.unload_agent("worker")
		agent = await template.instantiate(models=AgentModels(default=model))
		assert (await agent.get_session("s")).messages == committed
	finally:
		await host.close()


class SizedCheckpoints(InMemoryCheckpointStore):
	def __len__(self):
		return self.get_stats().checkpoints


class SizedMessages(DiskMessages):
	def __len__(self):
		return len(list(self.root.iterdir()))


async def test_empty_sized_host_stores_record_first_run_and_survive_reload(tmp_path):
	checkpoints, messages = SizedCheckpoints(), SizedMessages(tmp_path / "messages")
	assert not checkpoints and not messages
	host, template = compose(tmp_path, HostServices(checkpoint_store=checkpoints, message_store=messages))
	model = RecordingModel()
	try:
		agent = await template.instantiate(models=AgentModels(default=model))
		assert await agent.run("first", session_id="s", options=RunOptions(run_id="r")) == "answer"
		assert await checkpoints.get_latest_checkpoint("r")
		assert len(messages) == 1
		await host.unload_agent("worker")
		agent = await template.instantiate(models=AgentModels(default=model))
		assert "first" in str((await agent.get_session("s")).messages)
		assert await agent.resume_run("r") == "answer"
		assert len(model.requests) == 1
		await agent.reset_session("s")
		assert not messages
		await agent.run("new history", session_id="new", options=RunOptions(run_id="r2"))
		await agent.clear_sessions()
		assert not messages
	finally:
		await host.close()


class UnavailableMessages(DiskMessages):
	offline = False

	def require_available(self):
		if self.offline:
			raise OSError("message backend unavailable")

	async def load(self, scope_id, session_id):
		self.require_available()
		return await super().load(scope_id, session_id)

	async def delete(self, scope_id, session_id):
		self.require_available()
		await super().delete(scope_id, session_id)

	async def clear(self, scope_id):
		self.require_available()
		await super().clear(scope_id)


@pytest.mark.parametrize("operation", ["reset_session", "clear_sessions"])
async def test_failed_session_deletion_keeps_cached_history_readable_during_storage_outage(tmp_path, operation):
	store = UnavailableMessages(tmp_path / "messages")
	host, template = compose(tmp_path, HostServices(message_store=store))
	model = RecordingModel()
	try:
		agent = await template.instantiate(models=AgentModels(default=model))
		for session_id in ("a", "b"):
			await agent.run(f"History for {session_id}", session_id=session_id)
		before = {key: deepcopy((await agent.get_session(key)).messages) for key in ("a", "b")}
		disk_before = {path.name: path.read_bytes() for path in store.root.iterdir()}
		store.offline = True
		with pytest.raises(OSError, match="message backend unavailable"):
			if operation == "reset_session":
				await agent.reset_session("a")
			else:
				await agent.clear_sessions()
		assert {key: (await agent.get_session(key)).messages for key in before} == before
		assert {path.name: path.read_bytes() for path in store.root.iterdir()} == disk_before
		store.offline = False
		await host.unload_agent("worker")
		agent = await template.instantiate(models=AgentModels(default=model))
		assert {key: (await agent.get_session(key)).messages for key in before} == before
		if operation == "reset_session":
			await agent.reset_session("a")
			assert (await agent.get_session("b")).messages == before["b"]
		else:
			await agent.clear_sessions()
		assert await agent.find_session("a") is None
	finally:
		await host.close()


async def test_reloaded_template_replaces_host_prompt_without_losing_input_system_instruction(tmp_path):
	store = DiskMessages(tmp_path / "messages")
	host, template = compose(tmp_path, HostServices(message_store=store), system_prompt="Host prompt v1")
	model = RecordingModel()
	instruction = {"role": "system", "content": "Input-owned instruction"}
	try:
		agent = await template.instantiate(models=AgentModels(default=model))
		await agent.run([LLMMessage(**instruction), LLMMessage(role="user", content="first")], session_id="s")
		assert instruction in model.requests[-1]
		assert "Host prompt v1" not in str((await agent.get_session("s")).messages)
		await host.unload_agent("worker")
		agent = await template.instantiate(
			models=AgentModels(default=model), overrides={"system_prompt": "Host prompt v2"}
		)
		await agent.run("second", session_id="s")
		assert model.requests[-1][0] == {"role": "system", "content": "Host prompt v2"}
		assert instruction in model.requests[-1]
		assert "Host prompt v1" not in str(model.requests[-1])
		assert "Host prompt v2" not in str((await agent.get_session("s")).messages)
	finally:
		await host.close()


@pytest.mark.parametrize("source_prompt", ["Host prompt v1", ""])
async def test_resume_fork_and_rewind_keep_recorded_prompt_out_of_session_history(tmp_path, source_prompt):
	store, checkpoints = DiskMessages(tmp_path / "messages"), InMemoryCheckpointStore()
	host, template = compose(
		tmp_path, HostServices(message_store=store, checkpoint_store=checkpoints), system_prompt=source_prompt
	)
	model = RecordingModel()
	instruction = {"role": "system", "content": "Input-owned instruction"}
	try:
		agent = await template.instantiate(models=AgentModels(default=model))
		await agent.run(
			[LLMMessage(**instruction), LLMMessage(role="user", content="first")],
			session_id="s",
			options=RunOptions(run_id="source"),
		)
		checkpoint = await checkpoints.get_latest_checkpoint("source")
		assert checkpoint.state["system_prompt"] == source_prompt
		await host.unload_agent("worker")
		agent = await template.instantiate(
			models=AgentModels(default=model), overrides={"system_prompt": "Host prompt v2"}
		)
		branch = await agent.fork_run("source", checkpoint.id)
		assert instruction in (await agent.get_session(branch.session_id)).messages
		assert await agent.resume_run(branch.run_id, "continue") == "answer"
		assert instruction in model.requests[-1]
		assert "Host prompt v2" not in str(model.requests[-1])
		await agent.run("new run", session_id=branch.session_id, options=RunOptions(run_id="next"))
		assert model.requests[-1][0] == {"role": "system", "content": "Host prompt v2"}
		assert "Host prompt v1" not in str(model.requests[-1])
		await agent.rewind_session(branch.session_id, before_run_id="next")
		history = (await agent.get_session(branch.session_id)).messages
		assert instruction in history and "Host prompt" not in str(history)
		await agent.run("after rewind", session_id=branch.session_id)
		assert instruction in model.requests[-1] and "Host prompt v1" not in str(model.requests[-1])
		assert model.requests[-1][0] == {"role": "system", "content": "Host prompt v2"}
	finally:
		await host.close()


@pytest.mark.parametrize("source", ["missing", None, 0])
async def test_resume_and_fork_require_explicit_checkpoint_prompt_source(tmp_path, source):
	store = InMemoryCheckpointStore()
	host, template = compose(tmp_path, HostServices(checkpoint_store=store), system_prompt="Host prompt")
	model = RecordingModel()
	try:
		agent = await template.instantiate(models=AgentModels(default=model))
		await agent.run("first", options=RunOptions(run_id="source"))
		checkpoint = await store.get_latest_checkpoint("source")
		state = dict(checkpoint.state)
		if source == "missing":
			del state["system_prompt"]
		else:
			state["system_prompt"] = source
		invalid = replace(checkpoint, run_id="invalid", state=state)
		await store.save_checkpoint(invalid)
		with pytest.raises(StateConflictError, match="system_prompt"):
			await agent.resume_run("invalid")
		with pytest.raises(StateConflictError, match="system_prompt"):
			await agent.fork_run("invalid", invalid.id)
		assert len(model.requests) == 1
		assert await store.list_checkpoints("invalid") == [invalid]
	finally:
		await host.close()


@pytest.mark.parametrize("source", ["missing", None, 0])
async def test_rewind_rejects_missing_or_invalid_prompt_source_before_any_side_effect(tmp_path, source):
	store, checkpoints = DiskMessages(tmp_path / "messages"), InMemoryCheckpointStore()
	host, template = compose(
		tmp_path, HostServices(message_store=store, checkpoint_store=checkpoints), system_prompt="Current host prompt"
	)
	model = RecordingModel()
	try:
		agent = await template.instantiate(models=AgentModels(default=model))
		await agent.run("first", session_id="s", options=RunOptions(run_id="source"))
		start = next(item for item in await checkpoints.list_checkpoints("source") if item.state["phase"] == "start")
		state = {**start.state, "history_start": [{"role": "system", "content": "Legacy host prompt"}]}
		if source == "missing":
			del state["system_prompt"]
		else:
			state["system_prompt"] = source
		await checkpoints.save_checkpoint(replace(start, run_id="invalid", state=state))
		before = deepcopy((await agent.get_session("s")).messages)
		disk_before = {path.name: path.read_bytes() for path in store.root.iterdir()}
		assert not await agent.can_rewind("s", before_run_id="invalid")
		with pytest.raises(StateConflictError, match="system_prompt"):
			await agent.rewind_session("s", before_run_id="invalid")
		assert len(model.requests) == 1
		assert (await agent.get_session("s")).messages == before
		assert {path.name: path.read_bytes() for path in store.root.iterdir()} == disk_before
		assert await agent.can_rewind("s", before_run_id="source")
		await agent.rewind_session("s", before_run_id="source")
		await agent.run("after valid rewind", session_id="s")
		assert model.requests[-1][0] == {"role": "system", "content": "Current host prompt"}
		assert "Legacy host prompt" not in str(model.requests[-1])
	finally:
		await host.close()

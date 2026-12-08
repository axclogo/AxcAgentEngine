"""Public Host and Agent API contracts through real composition. 通过真实装配验证公开 Host 和 Agent 契约。"""

import asyncio
from dataclasses import FrozenInstanceError
from inspect import iscoroutinefunction

import pytest

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.host import (
	AgentDescription,
	AgentModels,
	AgentTemplate,
	ConcurrencyConfig,
	EventType,
	HostServices,
	InMemoryMessagePersistence,
	InvalidArgumentError,
	LLMMessage,
	LLMResponse,
	LLMStreamChunk,
	MessageDeliveryCode,
	MessageDeliveryError,
	MissingServiceError,
	NotFoundError,
	PluginRegistry,
	ReActPlugin,
	RunCancellation,
	RunOptions,
	SendMessageStatus,
	StrategyDescription,
	ToolCatalog,
	ToolDescription,
	create_host,
)
from tests.manifests import behavior_manifest


class LookupPlugin(BasePlugin):
	category = "capability"
	manifest = behavior_manifest("lookup")
	config_schema = config_schema([])
	tool_declarations = (
		ToolDeclaration(
			"lookup",
			"查询",
			"Lookup",
			description="Look up a value.",
			parameters={"type": "object", "properties": {}},
			invocation="agent",
			availability=None,
		),
	)

	def get_tools(self):
		async def lookup(args, context):
			return ToolOutput.text("found")

		return [ToolDefinition.from_declaration(self.tool_declarations[0], ToolExecution(execute=lookup))]


class PublicModel:
	model = "public-api"
	tool_name_mapping = None

	def __init__(self):
		self.started, self.release = asyncio.Event(), asyncio.Event()
		self.pause = False
		self.requests = []

	async def chat(self, messages, tools=None, **kwargs):
		self.requests.append(messages)
		self.started.set()
		if self.pause:
			await self.release.wait()
		return LLMResponse(LLMMessage(content="answer"))

	async def stream(self, messages, tools=None, **kwargs):
		response = await self.chat(messages, tools, **kwargs)
		yield LLMStreamChunk(content_delta=response.message.content)


@pytest.fixture
async def loaded(tmp_path):
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, LookupPlugin])
	host = create_host(plugin_registry=registry, services=HostServices(message_store=InMemoryMessagePersistence()))
	path = tmp_path / "worker.yaml"
	path.write_text("name: worker\nplugins: {react: {enabled: true}, lookup: {enabled: true}}")
	template: AgentTemplate = host.load_agent_template(str(path))
	model = PublicModel()
	agent = await template.instantiate(models=AgentModels(default=model))
	try:
		yield host, template, agent, model
	finally:
		model.release.set()
		await host.close()


async def test_public_names_remove_retired_aliases_and_template_is_async(loaded):
	host, template, agent, _ = loaded
	assert iscoroutinefunction(template.instantiate)
	assert not hasattr(template, "instantiate_async")
	for name in (
		"chat",
		"chat_with_messages",
		"stream",
		"stream_with_messages",
		"resume",
		"resume_stream",
		"stream_resume",
		"registry",
		"check_shutdown",
		"stop_admission",
		"call_host_operation",
	):
		assert not hasattr(agent, name)
	assert not hasattr(host, "compact_session")
	assert not hasattr(host, "get_compaction_state")


@pytest.mark.parametrize("streaming", [False, True])
async def test_anonymous_runs_do_not_read_or_update_named_session(loaded, streaming):
	_, _, agent, model = loaded
	await agent.run("saved history", session_id="named")
	before = (await agent.get_session("named")).to_dict()
	for text in ("anonymous first", "anonymous second"):
		if streaming:
			events = [event async for event in agent.stream_run(text, session_id=None)]
			assert events[-1].type == EventType.DONE
		else:
			assert await agent.run(text, session_id=None) == "answer"
		assert [message["content"] for message in model.requests[-1] if message["role"] == "user"] == [text]
	assert (await agent.get_session("named")).to_dict() == before
	await agent.run("next named", session_id="named")
	assert [message["content"] for message in model.requests[-1] if message["role"] == "user"] == [
		"saved history",
		"next named",
	]


async def test_get_find_and_reset_have_distinct_outcomes(loaded):
	host, _, agent, _ = loaded
	assert host.get_agent("worker") is agent
	assert host.find_agent("absent") is None
	with pytest.raises(NotFoundError, match="absent"):
		host.get_agent("absent")
	with pytest.raises(NotFoundError, match="absent"):
		await host.unload_agent("absent")
	assert await agent.find_session("new") is None
	with pytest.raises(NotFoundError, match="new"):
		await agent.get_session("new")
	with pytest.raises(NotFoundError, match="new"):
		await agent.reset_session("new")
	assert await agent.run("hello", session_id="one") == "answer"
	assert (await agent.get_session("one")).session_id == "one"
	await agent.reset_session("one")
	with pytest.raises(NotFoundError, match="one"):
		await agent.get_session("one")
	await agent.run("hello", session_id="two")
	await agent.clear_sessions()
	assert await agent.find_session("two") is None


async def test_saved_sessions_can_be_queried_after_agent_reload(loaded):
	host, template, agent, model = loaded
	await agent.run("saved", session_id="durable")
	await host.unload_agent("worker")
	reloaded = await template.instantiate(models=AgentModels(default=model))
	assert any(message.get("content") == "saved" for message in (await reloaded.get_session("durable")).messages)
	assert await reloaded.find_session("not-created") is None


async def test_typed_messages_options_and_inspection(loaded):
	_, _, agent, model = loaded
	assert (
		await agent.run(
			[LLMMessage(role="user", content="typed")], options=RunOptions(model_options={"temperature": 0})
		)
		== "answer"
	)
	assert model.requests[-1][-1] == {"role": "user", "content": "typed"}
	assert isinstance(agent.inspect(), AgentDescription)
	assert agent.inspect().strategy.name == "react"
	catalog = agent.tools
	assert isinstance(catalog, ToolCatalog)
	assert catalog.get_tool("lookup").declaration.name == "lookup"
	assert catalog.find_tool("unknown") is None
	assert catalog.list_tools() == agent.inspect().tools
	with pytest.raises(NotFoundError, match="unknown"):
		catalog.get_tool("unknown")
	with pytest.raises(FrozenInstanceError):
		catalog.get_tool("lookup").declaration = None
	await agent.close()
	assert catalog.get_tool("lookup").declaration.name == "lookup"


@pytest.mark.parametrize("input", [None, {}, [], ["bad"], [{"role": "user", "content": "bad"}]])
async def test_run_rejects_untyped_input(loaded, input):
	_, _, agent, model = loaded
	with pytest.raises(InvalidArgumentError, match="input"):
		await agent.run(input)
	assert model.requests == []


async def test_missing_optional_services_and_invalid_identifiers(loaded):
	host, _, agent, _ = loaded
	with pytest.raises(MissingServiceError, match="task_runtime"):
		_ = host.tasks
	with pytest.raises(MissingServiceError, match="checkpoint_store"):
		await agent.resume_run("missing")
	with pytest.raises(MissingServiceError, match="checkpoint_store"):
		await agent.fork_run("source", "cut")
	with pytest.raises(MissingServiceError, match="compression"):
		await agent.compact_session("session")
	with pytest.raises(InvalidArgumentError, match="session_id"):
		await agent.get_session("")
	with pytest.raises(InvalidArgumentError, match="options"):
		await agent.run("input", options={})
	with pytest.raises(NotFoundError, match="missing"):
		host.cancel_run("missing", reason="stop")
	with pytest.raises(InvalidArgumentError, match="reason"):
		host.cancel_run("missing", reason="")


async def test_cancellation_and_followup_return_typed_results(loaded):
	host, _, agent, model = loaded
	assert not host.is_run_active("active")
	with pytest.raises(InvalidArgumentError):
		host.is_run_active(" ")
	model.pause = True

	async def consume():
		return [event async for event in agent.stream_run("wait", options=RunOptions(run_id="active", stream=False))]

	pending = asyncio.create_task(consume())
	await asyncio.wait_for(model.started.wait(), 1)
	assert host.is_run_active("active")
	assert await agent.send_message("active", "next", message_id="message") is SendMessageStatus.ACCEPTED
	with pytest.raises(MessageDeliveryError) as duplicate:
		await agent.send_message("active", "changed", message_id="message")
	assert duplicate.value.code is MessageDeliveryCode.MESSAGE_ID_CONFLICT
	with pytest.raises(MessageDeliveryError) as foreign:
		await agent.send_message("active", "foreign", message_id="foreign", session_id="other")
	assert foreign.value.code is MessageDeliveryCode.OWNERSHIP_MISMATCH
	for index in range(127):
		await agent.send_message("active", "填充", message_id=f"fill-{index}")
	with pytest.raises(MessageDeliveryError) as full:
		await agent.send_message("active", "满了", message_id="overflow")
	assert full.value.code is MessageDeliveryCode.FULL
	cancelled = host.cancel_run("active", reason="requested by user")
	assert isinstance(cancelled, RunCancellation)
	assert cancelled.reason == "requested by user" and not cancelled.already_cancelled
	assert host.cancel_run("active", reason="requested again").already_cancelled
	assert host.is_run_active("active")
	assert (await asyncio.wait_for(pending, 1))[-1].type == EventType.CANCELLED
	assert not host.is_run_active("active")


@pytest.mark.parametrize(
	"options", [{"run_id": ""}, {"run_id": 0}, {"stream": 1}, {"stream_idle_timeout": 0}, {"metadata": {"run_id": "x"}}]
)
def test_invalid_run_options_are_rejected_at_construction(options):
	with pytest.raises(InvalidArgumentError):
		RunOptions(**options)


@pytest.mark.parametrize("options", [{"max_concurrent_runs": 0}, {"max_concurrent_runs": True}, {"queue_timeout": 0}])
def test_concurrency_absence_is_none_not_zero(options):
	assert ConcurrencyConfig().max_concurrent_runs is None
	assert ConcurrencyConfig().queue_timeout is None
	with pytest.raises(InvalidArgumentError):
		ConcurrencyConfig(**options)


@pytest.mark.parametrize("timeout", [float("nan"), float("inf"), -float("inf")])
def test_concurrency_rejects_nonfinite_seconds(timeout):
	with pytest.raises(InvalidArgumentError, match="queue_timeout"):
		ConcurrencyConfig(queue_timeout=timeout)


def test_message_role_is_finite():
	with pytest.raises(InvalidArgumentError, match="role"):
		LLMMessage(role="unknown", content="invalid")


async def test_public_description_types(loaded):
	_, _, agent, _ = loaded
	description = agent.inspect()
	assert isinstance(description.strategy, StrategyDescription)
	tool = agent.tools.get_tool("lookup")
	assert isinstance(tool, ToolDescription)
	assert tool.declaration.name == "lookup"
	assert tool.declaration.parameters == {"type": "object", "properties": {}}
	assert tool.declaration.invocation == "agent"


async def test_public_fork_and_rewind_results(tmp_path):
	from axc_agent_engine.host import ForkCleanupResult, ForkedRun, InMemoryCheckpointStore, RewindResult

	store = InMemoryCheckpointStore()
	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	host = create_host(plugin_registry=registry, services=HostServices(checkpoint_store=store))
	path = tmp_path / "fork.yaml"
	path.write_text("name: worker\nplugins: {react: {enabled: true}}")
	try:
		agent = await host.load_agent_template(str(path)).instantiate(models=AgentModels(default=PublicModel()))
		await agent.run("first", session_id="history", options=RunOptions(run_id="first"))
		cut = next(item for item in await store.list_checkpoints("first") if item.forkable)
		branch = await agent.fork_run("first", cut.id)
		assert isinstance(branch, ForkedRun)
		assert await agent.resume_run(branch.run_id) == "answer"
		cleanup = await agent.discard_fork(branch.run_id, branch_session_id=branch.session_id)
		assert isinstance(cleanup, ForkCleanupResult)
		assert await agent.find_session(branch.session_id) is None
		await agent.run("second", session_id="history", options=RunOptions(run_id="second"))
		rewound = await agent.rewind_session("history", before_run_id="second")
		assert isinstance(rewound, RewindResult)
		assert rewound.removed_messages > 0 and rewound.kept_messages > 0
	finally:
		await host.close()


@pytest.mark.parametrize("streaming", [False, True])
async def test_missing_resume_is_not_found_and_releases_run_claim(tmp_path, streaming):
	from axc_agent_engine.host import InMemoryCheckpointStore

	store, model = InMemoryCheckpointStore(), PublicModel()
	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	host = create_host(plugin_registry=registry, services=HostServices(checkpoint_store=store))
	path = tmp_path / "resume.yaml"
	path.write_text("name: worker\nplugins: {react: {enabled: true}}")
	try:
		agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
		with pytest.raises(NotFoundError, match="missing"):
			if streaming:
				[event async for event in agent.stream_resume_run("missing")]
			else:
				await agent.resume_run("missing")
		assert model.requests == []
		assert await store.list_runs() == []
		with pytest.raises(NotFoundError, match="missing"):
			host.cancel_run("missing", reason="already released")
		assert await agent.run("recover", options=RunOptions(run_id="missing")) == "answer"
		if streaming:
			events = [event async for event in agent.stream_resume_run("missing")]
			assert events[-1].type == EventType.DONE and events[-1].content == "answer"
		else:
			assert await agent.resume_run("missing") == "answer"
		assert len(model.requests) == 1
	finally:
		await host.close()


async def test_public_compaction_result(tmp_path):
	from axc_agent_engine.host import CompactionState, CompressPlugin, InMemoryKVStore

	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, CompressPlugin])
	host = create_host(plugin_registry=registry, services=HostServices(kv_store=InMemoryKVStore()))
	path = tmp_path / "compact.yaml"
	path.write_text("name: worker\nplugins: {react: {enabled: true}, compress: {enabled: true}}")
	try:
		agent = await host.load_agent_template(str(path)).instantiate(models=AgentModels(default=PublicModel()))
		await agent.run("first", session_id="history")
		state = await agent.compact_session("history")
		assert isinstance(state, CompactionState)
		assert state.summary == "answer"
		assert await agent.get_compaction_state("history") == state
	finally:
		await host.close()


@pytest.mark.parametrize("session_id", [None, 123, "", " "])
async def test_compaction_rejects_invalid_session_before_plugin_lookup(loaded, session_id):
	_, _, agent, _ = loaded
	with pytest.raises(InvalidArgumentError, match="session_id"):
		await agent.compact_session(session_id)


async def test_missing_template_reports_resource_id(loaded):
	host, _, _, _ = loaded
	with pytest.raises(NotFoundError, match="absent-agent.yaml"):
		host.load_agent_template("/absent-agent.yaml")


async def test_completed_inbox_reports_closed_with_structured_reason(tmp_path):
	from axc_agent_engine.host import InMemoryCheckpointStore

	host = create_host(services=HostServices(checkpoint_store=InMemoryCheckpointStore()))
	path = tmp_path / "agent.yaml"
	path.write_text("name: worker\nruntime: {strategy: react}\n")
	try:
		agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=PublicModel()))
		await agent.run("finish", options=RunOptions(run_id="done"))
		assert not host.is_run_active("done")
		with pytest.raises(MessageDeliveryError) as closed:
			await agent.send_message("done", "too late", message_id="new")
		assert closed.value.code is MessageDeliveryCode.CLOSED
		with pytest.raises(MessageDeliveryError) as foreign:
			await agent.send_message("done", "wrong session", message_id="new", session_id="other")
		assert foreign.value.code is MessageDeliveryCode.OWNERSHIP_MISMATCH
	finally:
		await host.close()

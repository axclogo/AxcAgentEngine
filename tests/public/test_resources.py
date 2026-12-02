"""Public resource contracts with state and lifetime checks. 公开资源契约的状态与生命周期验证。"""

import asyncio
from typing import Any

import pytest

from axc_agent_engine.host import (
	AgentModels,
	AuditEvent,
	AuditSink,
	ExecutionTimeoutError,
	HostServices,
	InMemoryAuditSink,
	InMemoryKVStore,
	InMemoryMessageBus,
	InMemoryMessagePersistence,
	InMemorySpanStore,
	InMemoryVectorStore,
	InputProvider,
	InputProviderResult,
	InvalidArgumentError,
	KVStore,
	LLMConfig,
	LLMMessage,
	LLMProvider,
	LLMResponse,
	LLMStreamChunk,
	MessageBus,
	MessagePersistence,
	NotFoundError,
	PluginRegistry,
	RateLimitedProvider,
	ReActPlugin,
	RunOptions,
	SpanStore,
	StateConflictError,
	VectorSearchMatch,
	VectorStore,
	create_host,
)


class Model:
	model = "resource-test"
	tool_name_mapping = None

	def __init__(self):
		self.closed = False
		self.stream_closed = 0

	async def chat(self, messages, tools=None, **kwargs):
		return LLMResponse(LLMMessage(content=messages[-1]["content"]))

	async def stream(self, messages, tools=None, **kwargs):
		try:
			yield LLMStreamChunk(content_delta=messages[-1]["content"])
			await asyncio.Event().wait()
		finally:
			self.stream_closed += 1

	async def ask(self, prompt, **kwargs):
		return prompt

	async def close(self):
		self.closed = True


class PrefixInput:
	async def process(self, messages: list[dict[str, Any]], context: dict[str, Any]) -> InputProviderResult:
		return InputProviderResult(messages=[{**item, "content": "normalized:" + item["content"]} for item in messages])


async def test_host_uses_typed_resources_and_does_not_close_host_owned_model(tmp_path):
	provider: LLMProvider = Model()
	input_provider: InputProvider = PrefixInput()
	messages: MessagePersistence = InMemoryMessagePersistence()
	kv: KVStore = InMemoryKVStore()
	spans: SpanStore = InMemorySpanStore()
	audit: AuditSink = InMemoryAuditSink()
	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	host = create_host(
		plugin_registry=registry,
		services=HostServices(
			message_store=messages, kv_store=kv, span_store=spans, audit_sink=audit, input_provider=input_provider
		),
	)
	path = tmp_path / "resource.yaml"
	path.write_text("name: resource\nplugins: {react: {enabled: true}}\nruntime: {max_rounds: 1}\n")
	try:
		agent = await host.load_agent_template(str(path)).instantiate(models=AgentModels(default=provider))
		assert await agent.run("hello", session_id="saved", options=RunOptions(stream=False)) == "normalized:hello"
		assert (await agent.get_session("saved")).messages
	finally:
		await host.close()
	assert not provider.closed
	await provider.close()
	assert provider.closed


async def test_kv_missing_expiry_capacity_and_empty_values(monkeypatch):
	now = [100.0]
	monkeypatch.setattr("axc_agent_engine.adapters.storage.in_memory.time.time", lambda: now[0])
	store: KVStore = InMemoryKVStore(max_size=1, ttl_seconds=1)
	await store.set_value("empty", {})
	assert await store.get_value("empty") == {}
	await store.set_value("new", {"value": 1})
	assert await store.find_value("empty") is None
	with pytest.raises(NotFoundError, match="empty"):
		await store.get_value("empty")
	now[0] = 101.0
	with pytest.raises(NotFoundError, match="new"):
		await store.delete_value("new")
	assert await store.list_keys() == []
	await store.set_value("live", {})
	await store.delete_value("live")
	with pytest.raises(NotFoundError, match="live"):
		await store.delete_value("live")
	for method in (store.get_value, store.find_value, store.delete_value, store.list_keys):
		with pytest.raises(InvalidArgumentError):
			await method("")
	with pytest.raises(InvalidArgumentError):
		await store.set_value("", {})


@pytest.mark.parametrize("value", [0, -1, True, float("inf"), float("nan"), "1"])
def test_public_timeouts_reject_invalid_values(value):
	for construct in (
		lambda: InMemoryKVStore(ttl_seconds=value),
		lambda: InMemoryMessageBus(idle_timeout_seconds=value),
		lambda: LLMConfig(base_url="http://localhost", api_key="test", model="test", rate_limit_queue_timeout=value),
		lambda: RateLimitedProvider(Model(), queue_timeout=value),
	):
		with pytest.raises(InvalidArgumentError):
			construct()


@pytest.mark.parametrize("value", [0, -1, True, 1.5])
def test_public_capacities_reject_values_that_cannot_retain_records(value):
	for construct in (
		lambda: InMemoryKVStore(max_size=value),
		lambda: InMemoryMessagePersistence(max_sessions=value),
		lambda: InMemorySpanStore(max_spans=value),
		lambda: InMemoryVectorStore(max_entries=value),
		lambda: InMemoryAuditSink(max_events=value),
		lambda: LLMConfig(base_url="http://localhost", api_key="test", model="test", max_concurrent_requests=value),
		lambda: RateLimitedProvider(Model(), requests_per_minute=value),
	):
		with pytest.raises(InvalidArgumentError):
			construct()


async def test_bus_request_failure_and_close_release_consumers():
	bus: MessageBus = InMemoryMessageBus()
	with pytest.raises(ExecutionTimeoutError, match="unanswered"):
		await bus.request("unanswered", {}, timeout=0.001)
	with pytest.raises(InvalidArgumentError):
		await bus.request("invalid", {}, timeout=0)
	subscription = bus.subscribe("events")
	reader = asyncio.create_task(anext(subscription))
	await asyncio.sleep(0)
	await bus.publish("events", {"kind": "ready"})
	assert await reader == {"kind": "ready"}
	await subscription.aclose()
	await bus.close()
	with pytest.raises(StateConflictError, match="events"):
		await bus.publish("events", {})
	with pytest.raises(StateConflictError, match="events"):
		await anext(bus.subscribe("events"))
	assert bus._channels == {}


async def test_vector_results_have_declared_fields_and_batch_errors_are_atomic():
	store: VectorStore = InMemoryVectorStore()
	with pytest.raises(InvalidArgumentError, match="equal lengths"):
		await store.add(["one", "two"], [[1, 0]], [{}, {}])
	assert await store.search([1, 0]) == []
	ids = await store.add(["one"], [[1, 0]], [{"source": "test"}])
	match: VectorSearchMatch = (await store.search([1, 0]))[0]
	assert match == {"id": ids[0], "text": "one", "score": 1.0, "metadata": {"source": "test"}}
	with pytest.raises(InvalidArgumentError, match="top_k"):
		await store.search([1, 0], top_k=0)
	await store.delete(ids)
	assert await store.search([1, 0]) == []


async def test_audit_custom_event_types_are_filtered_explicitly():
	store = InMemoryAuditSink(max_events=1)
	await store.record(AuditEvent(type="custom.old"))
	event = AuditEvent(type="custom.current", metadata={"user": "tester"})
	await store.record(event)
	assert await store.list_events() == [event]
	assert await store.list_events("custom.old") == []
	assert await store.list_events("custom.current") == [event]
	with pytest.raises(InvalidArgumentError):
		await store.list_events("")


async def test_rate_limit_stream_close_releases_source_and_allows_next_call():
	model = Model()
	provider = RateLimitedProvider(model, max_concurrent=1, queue_timeout=0.1)
	stream = provider.stream([{"role": "user", "content": "first"}])
	assert (await anext(stream)).content_delta == "first"
	await stream.aclose()
	assert model.stream_closed == 1
	assert (await provider.chat([{"role": "user", "content": "second"}])).message.content == "second"
	assert await provider.ask("third") == "third"
	await provider.close()
	assert model.closed


@pytest.mark.parametrize(
	"values",
	[
		{},
		{"use_shell": True},
		{"argv": ["echo"], "command": "echo"},
		{"argv": ["echo"], "command": "echo", "use_shell": True},
		{"argv": ["echo"], "cwd": ""},
		{"argv": ["echo"], "timeout": 0},
	],
)
def test_command_requests_reject_ambiguous_inputs(values):
	from axc_agent_engine.host import CommandSpec

	with pytest.raises(InvalidArgumentError):
		CommandSpec(**values)


def test_command_data_exposes_optional_values_without_magic_strings():
	from axc_agent_engine.host import CommandResult, CommandSpec

	spec = CommandSpec(argv=["echo", "value"], timeout=None)
	assert spec.command is None and spec.cwd is None and spec.timeout is None
	result = CommandResult(exit_code=0, stdout="value\n")
	assert result.stdout_path is None and result.stderr_path is None
	assert result.stdout == "value\n"


def test_resource_errors_keep_the_common_public_error_category():
	from axc_agent_engine.extensions.resources import ResourceRegistry
	from axc_agent_engine.host import NotFoundError, ResourceError

	with pytest.raises(ResourceError, match="missing-resource") as error:
		ResourceRegistry().require("missing-resource")
	assert isinstance(error.value, NotFoundError)


def test_public_host_types_exclude_plugin_lifecycle_channels():
	from axc_agent_engine.host import Agent, AgentTemplate, Host

	assert "capabilities" not in Host.__dict__ and "resources" not in Host.__dict__
	assert not hasattr(Host, "capabilities") and not hasattr(Host, "resources")
	assert not hasattr(Agent, "_check_shutdown") and not hasattr(Agent, "_stop_admission")
	assert not hasattr(AgentTemplate, "instantiate_async")


async def test_template_resource_failures_use_public_error_categories(tmp_path, monkeypatch):
	from pathlib import Path

	from axc_agent_engine.host import ConfigError, HostActionRequiredError

	host = create_host()
	path = tmp_path / "agent.yaml"
	try:
		with pytest.raises(InvalidArgumentError, match=str(tmp_path)):
			host.load_agent_template(str(tmp_path))
		with pytest.raises(InvalidArgumentError, match="path"):
			host.load_agent_template(42)
		path.write_bytes(b"\xff\xfe")
		with pytest.raises(ConfigError, match="UTF-8"):
			host.load_agent_template(str(path))
		path.write_text("name: example\n")
		assert host.load_agent_template(path).config.name == "example"
		path.write_text("name: example\nsystem_prompt_file: absent.txt\n")
		with pytest.raises(NotFoundError, match="absent.txt"):
			host.load_agent_template(str(path))
		with monkeypatch.context() as patch:

			def denied(self, *args, **kwargs):
				raise PermissionError("resource not readable")

			patch.setattr(Path, "read_text", denied)
			with pytest.raises(HostActionRequiredError, match="agent.yaml") as error:
				host.load_agent_template(str(path))
			assert isinstance(error.value.__cause__, PermissionError)
	finally:
		await host.close()

"""Tests for Engine — agent loading, lifecycle, configuration."""

import pytest

from axc_agent_engine.adapters.commands.local import LocalSubprocessExecutor
from axc_agent_engine.adapters.llm.config import LLMConfig
from axc_agent_engine.adapters.storage.audit import InMemoryAuditSink
from axc_agent_engine.adapters.storage.checkpoints import InMemoryCheckpointStore
from axc_agent_engine.adapters.storage.in_memory import InMemoryMessagePersistence
from axc_agent_engine.extensions import PluginContext
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema
from axc_agent_engine.extensions.errors import (
	InvalidArgumentError,
	MissingServiceError,
	NotFoundError,
	SchemaError,
)
from axc_agent_engine.extensions.host import HostServices
from axc_agent_engine.extensions.input import InputProviderResult
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.resources import ResourceRegistry
from axc_agent_engine.extensions.run_request import RunOptions, RunRequest
from axc_agent_engine.extensions.schema import LLMMessage
from axc_agent_engine.plugins.general.context.compress.plugin import CompressPlugin
from axc_agent_engine.plugins.general.reasoning.react.plugin import ReActPlugin
from axc_agent_engine.plugins.runtime.agent_runtime.agent import Agent
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
from axc_agent_engine.plugins.runtime.workflow_runtime.workflow import WorkflowResumePlan, WorkflowStatus
from tests.host import host_engine
from tests.manifests import behavior_manifest


@pytest.fixture
def llm_config():
	return LLMConfig(base_url="http://localhost:8080", api_key="test", model="test-model")


@pytest.fixture
def agent_yaml(tmp_path):
	yaml_content = """
name: test_agent
description: A test agent
system_prompt: You are helpful
runtime:
  max_rounds: 10
  thinking: auto
plugins:
  react:
    enabled: true
  compress:
    enabled: true
"""
	path = tmp_path / "agent.yaml"
	path.write_text(yaml_content)
	return str(path)


@pytest.fixture
def compress_registry():
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, CompressPlugin])
	return registry


class CapturePlugin(BasePlugin):
	category = "capability"
	manifest = behavior_manifest("capture", name="Capture")
	required_resources = ("shared", "knowledge.index")
	config_schema = config_schema(
		[
			PluginConfigField(key="value", label="Value", type="string", description="Captured test value."),
		],
	)
	last_config = None
	last_ctx = None

	def initialize(self, config: dict, plugin_ctx: PluginContext) -> None:
		super().initialize(config, plugin_ctx)
		type(self).last_config = config
		type(self).last_ctx = plugin_ctx


class CloseErrorPlugin(BasePlugin):
	manifest = behavior_manifest("close_error")

	async def close(self):
		raise RuntimeError("close down")

	category = "capability"


class MetadataInputProvider:
	async def process(self, messages, context):
		return InputProviderResult(
			messages=[{"role": "user", "content": [{"type": "text", "text": "processed"}]}],
			artifacts=[{"artifact_id": "a1"}],
			metadata={"source": context["agent_name"]},
		)


class MissingWorkflowRuntime:
	async def run(self, request):
		if False:
			yield None

	async def resume(self, request):
		async for event in request.handler(WorkflowResumePlan(run_id=request.run_id, kind="missing")):
			yield event

	async def pause(self, run_id: str, reason: str = "") -> None:
		pass

	async def status(self, run_id: str):
		return WorkflowStatus.MISSING


@pytest.fixture
def agent_yaml_with_prompt_file(tmp_path):
	prompt_content = "You are a specialized agent"
	(tmp_path / "prompt.txt").write_text(prompt_content)
	yaml_content = """
name: prompt_file_agent
system_prompt_file: prompt.txt
plugins:
  react:
    enabled: true
"""
	path = tmp_path / "agent.yaml"
	path.write_text(yaml_content)
	return str(path)


class TestEngine:
	def test_init(self, llm_config):
		engine = host_engine()
		assert engine._agents == {}

	def test_init_with_provider(self, mock_llm):
		host_engine()
		agent_models = AgentModels(default=mock_llm)
		assert agent_models.default is mock_llm

	async def test_instantiate_agent(self, mock_llm, agent_yaml, compress_registry):
		engine = host_engine(plugin_registry=compress_registry)
		agent = await engine.load_agent_template(agent_yaml).instantiate(models=AgentModels(default=mock_llm))
		assert isinstance(agent, Agent)
		assert agent.name == "test_agent"

	async def test_default_plugin_registry_is_empty(self, mock_llm, agent_yaml):
		engine = host_engine()
		with pytest.raises(NotFoundError, match="compress"):
			await engine.load_agent_template(agent_yaml).instantiate(models=AgentModels(default=mock_llm))

	async def test_mock_provider_tool_name_mapping_falls_back_to_default(self, mock_llm, agent_yaml, compress_registry):
		engine = host_engine(plugin_registry=compress_registry)
		agent = await engine.load_agent_template(agent_yaml).instantiate(models=AgentModels(default=mock_llm))
		assert agent._registry.model_name("mcp.github.search") == "mcp_github_search"

	def test_load_agent_template_nonexistent(self, mock_llm):
		engine = host_engine()
		with pytest.raises(NotFoundError):
			engine.load_agent_template("/nonexistent/path.yaml")

	def test_load_agent_template_invalid_yaml(self, mock_llm, tmp_path):
		path = tmp_path / "bad.yaml"
		path.write_text("{{invalid yaml")
		engine = host_engine()
		with pytest.raises(SchemaError):
			engine.load_agent_template(str(path))

	def test_load_agent_template_schema_error(self, mock_llm, tmp_path):
		path = tmp_path / "bad.yaml"
		path.write_text("name: test\nunknown_field: x\n")
		engine = host_engine()
		with pytest.raises(SchemaError):
			engine.load_agent_template(str(path))

	async def test_instantiate_with_prompt_file(self, mock_llm, agent_yaml_with_prompt_file):
		engine = host_engine()
		agent = await engine.load_agent_template(agent_yaml_with_prompt_file).instantiate(
			models=AgentModels(default=mock_llm)
		)
		assert agent._system_prompt == "You are a specialized agent"

	async def test_get_agent(self, mock_llm, agent_yaml, compress_registry):
		engine = host_engine(plugin_registry=compress_registry)
		await engine.load_agent_template(agent_yaml).instantiate(models=AgentModels(default=mock_llm))
		agent = engine.get_agent("test_agent")
		assert agent is not None
		assert agent.name == "test_agent"

	def test_get_agent_nonexistent(self, llm_config):
		engine = host_engine()
		assert engine.find_agent("nope") is None

	async def test_list_agents(self, mock_llm, agent_yaml, compress_registry):
		engine = host_engine(plugin_registry=compress_registry)
		await engine.load_agent_template(agent_yaml).instantiate(models=AgentModels(default=mock_llm))
		agents = engine.list_agents()
		assert len(agents) == 1

	async def test_execution_services_injected_into_agent(self, mock_llm, agent_yaml, compress_registry):
		audit = InMemoryAuditSink()
		checkpoints = InMemoryCheckpointStore()
		command_executor = LocalSubprocessExecutor()
		engine = host_engine(
			plugin_registry=compress_registry,
			services=HostServices(audit_sink=audit, checkpoint_store=checkpoints, command_executor=command_executor),
		)
		agent = await engine.load_agent_template(agent_yaml).instantiate(models=AgentModels(default=mock_llm))
		ctx = agent._execution_context(RunRequest.create("", session_id="session-1"))
		assert ctx.services.audit_sink is audit
		assert ctx.services.checkpoint_store is checkpoints
		assert ctx.services.command_executor is command_executor
		assert ctx.state.metadata["agent_name"] == "test_agent"
		assert ctx.state.metadata["session_id"] == "session-1"
		assert ctx.runtime.agent_info.name == "test_agent"
		assert ctx.runtime.agent_info.session_id == "session-1"
		assert ctx.state.metadata["agent"]["name"] == "test_agent"
		assert ctx.state.metadata["agent"]["session_id"] == "session-1"

	async def test_instantiate_binds_models_mounts_metadata_and_overrides(self, mock_llm, tmp_path):
		CapturePlugin.last_config = None
		CapturePlugin.last_ctx = None
		path = tmp_path / "agent.yaml"
		path.write_text(
			"""
name: template_agent
system_prompt: base
runtime:
  max_rounds: 3
plugins:
  react:
    enabled: true
  capture:
    enabled: true
    value: from_yaml
""",
			encoding="utf-8",
		)
		registry = PluginRegistry()
		registry.register_plugins([ReActPlugin, CapturePlugin])
		engine = host_engine(resources={"shared": "engine"}, plugin_registry=registry)
		template = engine.load_agent_template(str(path))
		mounts = ResourceRegistry({"shared": "mount", "knowledge.index": object()})

		agent = await template.instantiate(
			models=AgentModels(default=mock_llm, utility=mock_llm),
			mounts=mounts,
			metadata={"tenant_id": "t1", "agent_name": "metadata_agent"},
			overrides={
				"runtime.max_rounds": 7,
				"plugins.capture.value": "from_override",
			},
		)

		assert agent._runtime.max_rounds == 7
		assert CapturePlugin.last_config["value"] == "from_override"
		assert CapturePlugin.last_ctx.default_model is mock_llm
		assert CapturePlugin.last_ctx.utility_model is mock_llm
		assert CapturePlugin.last_ctx.resources.require("shared") == "mount"
		assert CapturePlugin.last_ctx.resources.require("knowledge.index") is mounts.require("knowledge.index")
		ctx = agent._execution_context(
			RunRequest.create(input="", session_id="session-1", options=RunOptions(metadata={"tenant_id": "request"}))
		)
		assert ctx.state.metadata["tenant_id"] == "request"
		assert ctx.state.metadata["agent_name"] == "template_agent"

	def test_run_request_merges_run_id_from_run_options(self):
		request = RunRequest.create(
			input="hi", options=RunOptions(run_id="run-1", metadata={"external_trace_id": "trace-1001"})
		)
		assert request.metadata["run_id"] == "run-1"
		assert request.metadata["external_trace_id"] == "trace-1001"

	def test_run_request_generates_run_id(self):
		request = RunRequest.create(input="hi")
		assert request.metadata["run_id"]

	def test_run_request_rejects_conflicting_run_id_metadata(self):
		with pytest.raises(ValueError, match="instead of metadata.run_id"):
			RunRequest.create(input="hi", options=RunOptions(run_id="run-1", metadata={"run_id": "other"}))

	def test_run_request_rejects_invalid_context_types(self):
		with pytest.raises(InvalidArgumentError, match="RunOptions"):
			RunRequest.create(input="hi", options="bad")
		with pytest.raises(InvalidArgumentError, match="dictionaries"):
			RunRequest.create(input="hi", options=RunOptions(metadata=["bad"]))
		with pytest.raises(InvalidArgumentError, match="dictionaries"):
			RunRequest.create(input="hi", options=RunOptions(model_options="bad"))

	def test_run_request_rejects_metadata_run_id(self):
		with pytest.raises(InvalidArgumentError, match="metadata.run_id"):
			RunOptions(metadata={"run_id": 0})

	def test_run_request_rejects_integer_run_id(self):
		with pytest.raises(InvalidArgumentError, match="run_id"):
			RunOptions(run_id=0)

	async def test_instantiate_rejects_invalid_metadata_type(self, mock_llm, tmp_path):
		path = tmp_path / "agent.yaml"
		path.write_text(
			"name: metadata_agent\nsystem_prompt: base\nplugins: {react: {enabled: true}}\n", encoding="utf-8"
		)
		template = host_engine().load_agent_template(str(path))
		with pytest.raises(InvalidArgumentError, match="dictionaries"):
			await template.instantiate(models=AgentModels(default=mock_llm), metadata=[("tenant", "t")])

	@pytest.mark.asyncio
	async def test_resume_stream_rejects_conflicting_metadata_run_id(self, mock_llm, tmp_path):
		path = tmp_path / "agent.yaml"
		path.write_text(
			"name: metadata_agent\nsystem_prompt: base\nplugins: {react: {enabled: true}}\n", encoding="utf-8"
		)
		agent = await host_engine().load_agent_template(str(path)).instantiate(models=AgentModels(default=mock_llm))
		with pytest.raises(ValueError, match="conflicts with resume run"):
			[event async for event in agent.stream_resume_run("run-1", options=RunOptions(run_id="other"))]

	@pytest.mark.asyncio
	async def test_resume_stream_rejects_conflicting_run_options_run_id(self, mock_llm, tmp_path):
		path = tmp_path / "agent.yaml"
		path.write_text(
			"name: metadata_agent\nsystem_prompt: base\nplugins: {react: {enabled: true}}\n", encoding="utf-8"
		)
		agent = await host_engine().load_agent_template(str(path)).instantiate(models=AgentModels(default=mock_llm))
		with pytest.raises(ValueError, match="conflicts with resume run"):
			[event async for event in agent.stream_resume_run("run-1", options=RunOptions(run_id="other"))]

	@pytest.mark.asyncio
	async def test_resume_stream_rejects_invalid_context_types(self, mock_llm, tmp_path):
		path = tmp_path / "agent.yaml"
		path.write_text(
			"name: metadata_agent\nsystem_prompt: base\nplugins: {react: {enabled: true}}\n", encoding="utf-8"
		)
		agent = await host_engine().load_agent_template(str(path)).instantiate(models=AgentModels(default=mock_llm))
		with pytest.raises(InvalidArgumentError, match="dictionaries"):
			[
				event
				async for event in agent.stream_resume_run("run-1", options=RunOptions(metadata=[("run_id", "run-1")]))
			]
		with pytest.raises(InvalidArgumentError, match="RunOptions"):
			[event async for event in agent.stream_resume_run("run-1", options=[("run_id", "run-1")])]

	@pytest.mark.asyncio
	async def test_stream_with_messages_passes_metadata_to_run_request(self, mock_llm, tmp_path):
		path = tmp_path / "agent.yaml"
		path.write_text(
			"name: metadata_agent\nsystem_prompt: base\nplugins: {react: {enabled: true}}\n", encoding="utf-8"
		)
		agent = await host_engine().load_agent_template(str(path)).instantiate(models=AgentModels(default=mock_llm))
		seen = {}

		async def execute_stream(request):
			seen.update(request=request)
			if False:
				yield None

		agent._execute_stream = execute_stream
		metadata = {"external_trace_id": "trace-1001", "conversation_id": 123, "agent_profile_id": 9}
		events = [
			event
			async for event in agent.stream_run(
				[LLMMessage(role="user", content="hello")],
				session_id="session-1",
				options=RunOptions(run_id="run-1", metadata=metadata),
			)
		]
		assert events == []
		assert seen["request"].session_id == "session-1"
		assert seen["request"].options.run_id == "run-1"
		assert seen["request"].options.metadata == metadata

	@pytest.mark.asyncio
	async def test_chat_with_messages_extracts_text_and_preserves_host_metadata(self, mock_llm, tmp_path):
		path = tmp_path / "agent.yaml"
		path.write_text(
			"name: messages_agent\nsystem_prompt: base\nplugins: {react: {enabled: true}}\n", encoding="utf-8"
		)
		agent = await host_engine().load_agent_template(str(path)).instantiate(models=AgentModels(default=mock_llm))
		from unittest.mock import patch

		with patch.object(agent, "_execute_stream", wraps=agent._execute_stream) as stream:
			result = await agent.run(
				[
					LLMMessage(
						role="user", content=[{"type": "text", "text": "first"}, {"type": "text", "text": "second"}]
					)
				],
				options=RunOptions(metadata={"host_label": "demo"}),
			)
		assert result == "hello"
		assert stream.call_args.args[0].user_message == "first\nsecond"
		mock_llm.chat.assert_awaited_once()

		ctx = agent._execution_context(
			RunRequest.create(input="hi", options=RunOptions(model_options={"temperature": 0}))
		)
		assert ctx.runtime.llm_options == {"temperature": 0}

	async def test_run_request_metadata_reaches_execution_context(self, mock_llm, tmp_path):
		path = tmp_path / "agent.yaml"
		path.write_text(
			"name: metadata_agent\nsystem_prompt: base\nplugins: {react: {enabled: true}}\n", encoding="utf-8"
		)
		agent = await host_engine().load_agent_template(str(path)).instantiate(models=AgentModels(default=mock_llm))
		request = RunRequest.create(
			input=[LLMMessage(role="user", content="hello")],
			session_id="session-1",
			stream=True,
			options=RunOptions(
				run_id="run-1",
				metadata={"external_trace_id": "trace-1001", "conversation_id": 123, "agent_profile_id": 9},
			),
		)
		ctx = agent._execution_context(request)
		metadata = ctx.state.metadata
		assert metadata["external_trace_id"] == "trace-1001"
		assert metadata["conversation_id"] == 123
		assert metadata["agent_profile_id"] == 9
		assert metadata["run_id"] == "run-1"
		assert metadata["session_id"] == "session-1"
		assert metadata["agent_name"] == "metadata_agent"

	@pytest.mark.asyncio
	async def test_done_event_contains_aggregated_usage(self, mock_llm, tmp_path):
		path = tmp_path / "agent.yaml"
		path.write_text("name: usage_agent\nsystem_prompt: base\nplugins: {react: {enabled: true}}\n", encoding="utf-8")
		agent = await host_engine().load_agent_template(str(path)).instantiate(models=AgentModels(default=mock_llm))
		events = [
			event async for event in agent.stream_run("hello", options=RunOptions(run_id="usage-run", stream=False))
		]
		done = next(event for event in events if event.type.value == "done")
		assert done.metadata["usage"]["input_tokens"] == 10
		assert done.metadata["usage"]["output_tokens"] == 5
		assert done.metadata["usage"]["total_tokens"] == 15

	@pytest.mark.asyncio
	async def test_engine_cancel_run_emits_cancelled(self, tmp_path):
		import asyncio

		from axc_agent_engine.extensions.schema import LLMMessage, LLMResponse

		class SlowLLM:
			model = "slow"

			async def chat(self, messages, tools=None, **kwargs):
				await asyncio.sleep(10)
				return LLMResponse(message=LLMMessage(content="late"))

			async def stream(self, messages, tools=None, **kwargs):
				raise AssertionError("chat expected")

			async def ask(self, prompt, **kwargs):
				return ""

			async def close(self):
				pass

		path = tmp_path / "agent.yaml"
		path.write_text(
			"name: cancel_agent\nsystem_prompt: base\nplugins: {react: {enabled: true}}\n", encoding="utf-8"
		)
		engine = host_engine()
		agent = await engine.load_agent_template(str(path)).instantiate(models=AgentModels(default=SlowLLM()))

		async def collect():
			return [
				event
				async for event in agent.stream_run("hello", options=RunOptions(run_id="cancel-run", stream=False))
			]

		task = asyncio.create_task(collect())
		for _ in range(100):
			if engine._run_control.token("cancel-run"):
				break
			await asyncio.sleep(0.01)
		assert engine.cancel_run("cancel-run", reason="user requested").run_id == "cancel-run"
		events = await task
		assert events[-1].type.value == "cancelled"
		assert events[-1].content == "user requested"

	async def test_instantiate_rejects_invalid_overrides(self, mock_llm, agent_yaml):
		engine = host_engine()
		template = engine.load_agent_template(agent_yaml)
		with pytest.raises(SchemaError):
			await template.instantiate(
				models=AgentModels(default=mock_llm),
				overrides={"runtime.max_rounds": 0},
			)
		with pytest.raises(SchemaError, match="Override path"):
			await template.instantiate(
				models=AgentModels(default=mock_llm),
				overrides={"plugins.graph.store": "graph.store"},
			)
		with pytest.raises(SchemaError, match="YAML-serializable"):
			await template.instantiate(
				models=AgentModels(default=mock_llm),
				overrides={"plugins.capture.value": object()},
			)

	@pytest.mark.asyncio
	async def test_unload_agent(self, mock_llm, agent_yaml, compress_registry):
		engine = host_engine(plugin_registry=compress_registry)
		await engine.load_agent_template(agent_yaml).instantiate(models=AgentModels(default=mock_llm))
		await engine.unload_agent("test_agent")
		assert engine.find_agent("test_agent") is None

	@pytest.mark.asyncio
	async def test_close(self, mock_llm, llm_config):
		engine = host_engine()
		await engine.close()
		# Should complete without error

	@pytest.mark.asyncio
	async def test_agent_input_provider_metadata_reset_and_error_paths(self, mock_llm, tmp_path):
		from axc_agent_engine.extensions.errors import ProviderError

		path = tmp_path / "agent.yaml"
		path.write_text("name: input_agent\nsystem_prompt: base\nplugins: {react: {enabled: true}}\n", encoding="utf-8")
		agent = (
			await host_engine(services=HostServices(input_provider=MetadataInputProvider()))
			.load_agent_template(str(path))
			.instantiate(
				models=AgentModels(default=mock_llm),
			)
		)
		executor_ctx = []
		original_create = agent._create_executor

		def capture_create(ctx):
			executor_ctx.append(ctx)
			return original_create(ctx)

		agent._create_executor = capture_create
		assert await agent.run("raw", session_id="s1") == "hello"
		assert executor_ctx[0].state.metadata["input_artifacts"] == [{"artifact_id": "a1"}]
		assert executor_ctx[0].state.metadata["input_metadata"] == {"source": "input_agent"}
		assert mock_llm.chat.call_args.args[0][-1]["content"] == [{"type": "text", "text": "processed"}]
		assert executor_ctx[0].state.total_input_tokens == 10
		assert await agent.get_session("s1") is not None
		await agent.reset_session("s1")
		assert await agent.find_session("s1") is None
		await agent.run("raw", session_id="s2")
		await agent.clear_sessions()
		assert await agent.find_session("s2") is None

		async def error_stream(request):
			from axc_agent_engine.extensions.events import Event

			yield Event.error("llm down")

		agent._execute_stream = error_stream
		with pytest.raises(ProviderError, match="llm down"):
			await agent.run("raw")

	@pytest.mark.asyncio
	async def test_sessions_remain_isolated_when_public_name_changes(self, mock_llm, tmp_path):
		path = tmp_path / "agent.yaml"
		path.write_text("name: base\nsystem_prompt: base\nplugins: {react: {enabled: true}}\n", encoding="utf-8")
		persistence = InMemoryMessagePersistence()
		engine = host_engine(services=HostServices(message_store=persistence))
		template = engine.load_agent_template(str(path))
		alpha_model = type(mock_llm)()
		beta_model = type(mock_llm)()
		alpha = await template.instantiate(
			models=AgentModels(default=alpha_model),
			overrides={"name": "alpha", "system_prompt": "alpha system"},
		)
		beta = await template.instantiate(
			models=AgentModels(default=beta_model),
			overrides={"name": "beta", "system_prompt": "beta system"},
		)

		await alpha.run("alpha secret", session_id="shared")
		await beta.run("beta question", session_id="shared")
		alpha_scope_id = alpha._session_manager._scope_id
		beta_scope_id = beta._session_manager._scope_id
		alpha.name = "renamed-alpha"
		await alpha.run("alpha follow-up", session_id="shared")

		beta_messages = beta_model.chat.call_args.args[0]
		alpha_messages = alpha_model.chat.call_args.args[0]
		assert "alpha secret" not in [message.get("content") for message in beta_messages]
		assert "beta question" not in [message.get("content") for message in alpha_messages]
		assert "alpha secret" in [message.get("content") for message in alpha_messages]
		assert alpha._session_manager._scope_id == alpha_scope_id
		assert alpha_scope_id != beta_scope_id
		assert alpha._session_manager is not beta._session_manager

		await alpha.reset_session("shared")
		assert await persistence.load(alpha_scope_id, "shared") == []
		assert await persistence.load(beta_scope_id, "shared")

	@pytest.mark.asyncio
	async def test_agent_session_restores_from_scoped_persistence(self, mock_llm, tmp_path):
		path = tmp_path / "agent.yaml"
		path.write_text("name: persistent\nsystem_prompt: base\nplugins: {react: {enabled: true}}\n", encoding="utf-8")
		persistence = InMemoryMessagePersistence()
		first_engine = host_engine(services=HostServices(message_store=persistence))
		first_agent = await first_engine.load_agent_template(str(path)).instantiate(
			models=AgentModels(default=type(mock_llm)()),
		)
		await first_agent.run("remember me", session_id="s1")
		await first_engine.close()

		second_model = type(mock_llm)()
		second_engine = host_engine(services=HostServices(message_store=persistence))
		second_agent = await second_engine.load_agent_template(str(path)).instantiate(
			models=AgentModels(default=second_model),
		)
		await second_agent.run("what came before?", session_id="s1")

		contents = [message.get("content") for message in second_model.chat.call_args.args[0]]
		assert "remember me" in contents
		await second_engine.close()

	@pytest.mark.asyncio
	async def test_delete_session_uses_public_lifecycle_loaded_or_not(self, mock_llm, tmp_path):
		path = tmp_path / "persistent.yaml"
		path.write_text("name: persistent\nsystem_prompt: base\nplugins: {react: {enabled: true}}\n", encoding="utf-8")
		persistence = InMemoryMessagePersistence()
		engine = host_engine(services=HostServices(message_store=persistence))
		first = await engine.load_agent_template(str(path)).instantiate(models=AgentModels(default=type(mock_llm)()))
		await first.run("remember me", session_id="s1")
		await engine.delete_session("persistent", "s1")
		assert await first.find_session("s1") is None
		await engine.unload_agent("persistent")
		second = await engine.load_agent_template(str(path)).instantiate(models=AgentModels(default=type(mock_llm)()))
		await second.run("fresh", session_id="s1")
		contents = [message.get("content") for message in second._default_model.chat.call_args.args[0]]
		assert "remember me" not in contents
		await engine.close()

	@pytest.mark.asyncio
	async def test_concurrent_agents_isolate_same_session_id(self, mock_llm, tmp_path):
		import asyncio

		path = tmp_path / "agent.yaml"
		path.write_text("name: base\nsystem_prompt: base\nplugins: {react: {enabled: true}}\n", encoding="utf-8")
		persistence = InMemoryMessagePersistence()
		engine = host_engine(services=HostServices(message_store=persistence))
		template = engine.load_agent_template(str(path))
		alpha_model = type(mock_llm)()
		beta_model = type(mock_llm)()
		barrier = asyncio.Barrier(2)

		def wait_for_peer(model):
			async def chat(*args, **kwargs):
				await barrier.wait()
				return model.chat.return_value

			return chat

		alpha_model.chat.side_effect = wait_for_peer(alpha_model)
		beta_model.chat.side_effect = wait_for_peer(beta_model)
		alpha = await template.instantiate(models=AgentModels(default=alpha_model), overrides={"name": "alpha"})
		beta = await template.instantiate(models=AgentModels(default=beta_model), overrides={"name": "beta"})

		await asyncio.wait_for(
			asyncio.gather(
				alpha.run("alpha concurrent", session_id="shared"), beta.run("beta concurrent", session_id="shared")
			),
			timeout=2.0,
		)

		alpha_contents = [message.get("content") for message in alpha_model.chat.call_args.args[0]]
		beta_contents = [message.get("content") for message in beta_model.chat.call_args.args[0]]
		assert "beta concurrent" not in alpha_contents
		assert "alpha concurrent" not in beta_contents
		assert await persistence.load(alpha._session_manager._scope_id, "shared")
		assert await persistence.load(beta._session_manager._scope_id, "shared")

	@pytest.mark.asyncio
	async def test_reset_all_sessions_clears_only_current_scope(self, mock_llm, tmp_path):
		path = tmp_path / "agent.yaml"
		path.write_text("name: base\nsystem_prompt: base\nplugins: {react: {enabled: true}}\n", encoding="utf-8")
		persistence = InMemoryMessagePersistence()
		engine = host_engine(services=HostServices(message_store=persistence))
		template = engine.load_agent_template(str(path))
		alpha = await template.instantiate(models=AgentModels(default=type(mock_llm)()), overrides={"name": "alpha"})
		beta = await template.instantiate(models=AgentModels(default=type(mock_llm)()), overrides={"name": "beta"})
		await alpha.run("alpha one", session_id="one")
		await alpha.run("alpha two", session_id="two")
		await beta.run("beta shared", session_id="one")
		alpha_scope_id = alpha._session_manager._scope_id
		beta_scope_id = beta._session_manager._scope_id

		await alpha.clear_sessions()

		assert await persistence.load(alpha_scope_id, "one") == []
		assert await persistence.load(alpha_scope_id, "two") == []
		assert await persistence.load(beta_scope_id, "one")

	@pytest.mark.asyncio
	async def test_agent_resume_missing_error_and_close_failures(self, mock_llm, tmp_path):
		path = tmp_path / "agent.yaml"
		path.write_text(
			"name: resume_agent\nsystem_prompt: base\nplugins: {react: {enabled: true}}\n", encoding="utf-8"
		)
		agent = await host_engine().load_agent_template(str(path)).instantiate(models=AgentModels(default=mock_llm))
		agent._workflow_runtime = MissingWorkflowRuntime()
		with pytest.raises(MissingServiceError, match="checkpoint_store"):
			[event async for event in agent.stream_resume_run("missing-run")]
		with pytest.raises(MissingServiceError, match="checkpoint_store"):
			await agent.resume_run("missing-run")

		plugin = agent._plugin_manager.plugins[0]
		plugin.close = CloseErrorPlugin().close
		with pytest.raises(ExceptionGroup, match="Scope cleanup"):
			await agent.close()

		async def restored_close():
			pass

		plugin.close = restored_close
		await agent.close()

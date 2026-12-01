"""Shared test fixtures."""

from unittest.mock import AsyncMock

import pytest

from tests.models import TextProvider

pytest_plugins = ("tests.task_fixtures",)

from axc_agent_engine.core.context import ExecutionConfig, ExecutionContext, ExecutionServices, ExecutionState
from axc_agent_engine.core.schema import ToolDefinition
from axc_agent_engine.plugins import PluginContext
from axc_agent_engine.storage.artifact_store import InMemoryArtifactStore
from axc_agent_engine.storage.in_memory import InMemoryKVStore, InMemoryMessagePersistence, InMemorySpanStore
from axc_agent_engine.tools.registry import ToolRegistry
from axc_agent_engine.tools.tool_output import ToolOutput


@pytest.fixture
def exec_config():
	return ExecutionConfig(system_prompt="test", max_rounds=10, stream=True)


@pytest.fixture
def exec_state():
	return ExecutionState()


@pytest.fixture
def exec_ctx(exec_config, exec_state):
	return ExecutionContext(config=exec_config, state=exec_state)


@pytest.fixture
def artifact_store():
	return InMemoryArtifactStore()


@pytest.fixture
def exec_ctx_with_services(exec_config, exec_state, artifact_store):
	services = ExecutionServices(artifact_store=artifact_store)
	return ExecutionContext(config=exec_config, state=exec_state, services=services)


@pytest.fixture
def mock_llm():
	from axc_agent_engine.core.schema import LLMMessage, LLMResponse, LLMUsage

	class MockLLMProvider:
		model = "test-model"
		tool_name_mapping = None

		def __init__(self):
			self.chat = AsyncMock(
				return_value=LLMResponse(
					message=LLMMessage(role="assistant", content="hello"),
					usage=LLMUsage(input_tokens=10, output_tokens=5),
				)
			)
			self.ask = AsyncMock(return_value="test response")
			self.close = AsyncMock()

		async def stream(self, messages, tools=None, **kwargs):
			if False:
				yield None

	return MockLLMProvider()


@pytest.fixture
def plugin_ctx(mock_llm):
	from axc_agent_engine.storage.memory_tasks import InMemoryTaskStore
	from axc_agent_engine.storage.task_artifacts import InMemoryTaskArtifactStore
	from axc_agent_engine.tasks.execution import AgentTaskExecutor
	from axc_agent_engine.tasks.runtime import TaskResources, TaskRuntime
	from axc_agent_engine.tasks.verification import VerifierRegistry

	runtime = TaskRuntime(
		TaskResources("test", InMemoryTaskStore(), InMemoryTaskArtifactStore(), VerifierRegistry()),
		AgentTaskExecutor(lambda name: None),
	)
	return PluginContext(
		task_runtime=runtime,
		default_model=mock_llm,
		utility_model=TextProvider(lambda prompt, **kw: mock_llm.ask(prompt, **kw)),
		kv_store=InMemoryKVStore(),
		message_persistence=InMemoryMessagePersistence(),
		span_store=InMemorySpanStore(),
		artifact_store=InMemoryArtifactStore(),
	)


@pytest.fixture
def tool_registry():
	registry = ToolRegistry()

	async def echo(args, ctx) -> ToolOutput:
		return ToolOutput.text(args.get("text", ""))

	registry.register(
		ToolDefinition(
			name="echo",
			description="Echo text",
			is_read_only=True,
			parameters={"type": "object", "properties": {"text": {"type": "string"}}},
			execute=echo,
			display_name="测试工具",
		)
	)

	async def write_file(args, ctx) -> ToolOutput:
		return ToolOutput.json_output({"written": True})

	registry.register(
		ToolDefinition(
			name="write_file",
			description="Write file",
			is_read_only=False,
			parameters={"type": "object", "properties": {"path": {"type": "string"}}},
			execute=write_file,
			display_name="测试工具",
		)
	)
	return registry

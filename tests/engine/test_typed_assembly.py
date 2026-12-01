"""Typed assembly preserves ownership and explicit host resources. 类型化装配保留归属与显式宿主资源。"""

from dataclasses import FrozenInstanceError
from inspect import Parameter, signature

import pytest

from axc_agent_engine import (
	Agent,
	AgentDefinition,
	AgentModels,
	AgentResources,
	AgentScheduling,
	Engine,
	EngineServices,
	EngineStorage,
	InMemoryArtifactStore,
	ToolOptions,
	tool,
)
from axc_agent_engine.core.context import ExecutionServices
from axc_agent_engine.core.run_request import RunContext, RunRequest
from axc_agent_engine.core.schema import RuntimeConfig
from axc_agent_engine.core.session_manager import SessionManager
from axc_agent_engine.plugins.strategies.react import ReActPlugin
from axc_agent_engine.runtime.concurrency import ExecutionLimiter
from axc_agent_engine.workflow.memory_runtime import MemoryWorkflowRuntime
from tests.engine.test_architecture_regressions import Provider


@pytest.mark.parametrize("entry", [Engine, Agent, RunRequest.create, tool])
def test_refactored_entrypoints_have_explicit_signatures(entry):
	parameters = signature(entry).parameters.values()
	assert len(parameters) <= 5
	assert not any(p.kind in (Parameter.VAR_POSITIONAL, Parameter.VAR_KEYWORD) for p in parameters)


async def test_shared_host_ports_do_not_share_engine_run_ownership():
	store = InMemoryArtifactStore()
	ports = ExecutionServices(artifact_store=store)
	services = EngineServices(execution=ports, storage=EngineStorage())
	first, second = Engine(services=services), Engine(services=services)
	try:
		assert first._execution_services.artifact_store is store
		assert second._execution_services.artifact_store is store
		assert first._execution_services is not ports
		assert first._run_control is not second._run_control
		assert first.events is not second.events
		assert ports.run_control is ports.event_queue is ports.task_runtime is None
	finally:
		await first.close()
		await second.close()


async def test_false_valued_agent_resources_keep_their_identity():
	class FalseValue:
		def __bool__(self):
			return False

	class Sessions(FalseValue, SessionManager):
		pass

	class Services(FalseValue, ExecutionServices):
		pass

	class Workflow(FalseValue, MemoryWorkflowRuntime):
		pass

	class Limiter(FalseValue, ExecutionLimiter):
		pass

	store = InMemoryArtifactStore()
	sessions, services, workflow, limiter = Sessions("owned"), Services(artifact_store=store), Workflow(), Limiter()
	agent = Agent(
		[ReActPlugin()],
		definition=AgentDefinition("owned", "", "", RuntimeConfig()),
		models=AgentModels(default=Provider()),
		resources=AgentResources(sessions, services=services, scheduling=AgentScheduling(limiter, workflow)),
	)
	assert agent._session_manager is sessions
	assert agent._workflow_runtime is workflow
	assert agent._engine_limiter is limiter
	assert agent._services.artifact_store is store
	assert services.run_control is None
	assert await agent.chat("hello") == "ok"
	await agent.close()


def test_request_context_is_snapshotted_without_mutating_shared_input():
	raw = RunContext(llm_options={"stop": ["END"]}, metadata={"labels": ["initial"]})
	first = RunRequest.create("one", context=raw)
	second = RunRequest.create("two", context=raw)
	first.metadata["labels"].append("changed")
	first.llm_options["stop"].append("STOP")
	assert second.metadata["labels"] == raw.metadata["labels"] == ["initial"]
	assert second.llm_options["stop"] == raw.llm_options["stop"] == ["END"]
	assert first.metadata["run_id"] != second.metadata["run_id"]
	assert "run_id" not in raw.metadata
	with pytest.raises(FrozenInstanceError):
		raw.metadata = {}


def test_tool_options_bind_policy_without_changing_callable_defaults():
	from axc_agent_engine.tools.tool_output import ToolOutput

	@tool(name="lookup", display_name="查询", options=ToolOptions(is_read_only=True, timeout=7, deferred=True))
	async def lookup(query: str, limit: int = 3) -> ToolOutput:
		return ToolOutput.text(f"{query}:{limit}")

	definition = lookup.tool_definition
	assert definition.parameters["required"] == ["query"]
	assert definition.parameters["properties"]["limit"]["default"] == 3
	assert (definition.is_read_only, definition.timeout, definition.deferred) == (True, 7, True)


@pytest.mark.parametrize("entry", [Engine, "memory", "simulation"])
def test_old_positional_resources_are_not_reinterpreted(entry):
	from axc_agent_engine.plugins.builtin.memory.support.service import MemoryService
	from axc_agent_engine.sidecar.simulation import SimulationRunner

	call, arguments = (
		(MemoryService, (0.9,))
		if entry == "memory"
		else (SimulationRunner, ({}, object()))
		if entry == "simulation"
		else (Engine, (object(),))
	)
	with pytest.raises(TypeError):
		call(*arguments)

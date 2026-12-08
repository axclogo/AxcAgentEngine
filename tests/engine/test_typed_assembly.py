"""Typed assembly preserves ownership and explicit host resources. 类型化装配保留归属与显式宿主资源。"""

from dataclasses import FrozenInstanceError
from inspect import Parameter, signature

import pytest

from axc_agent_engine.adapters.storage.artifact_store import InMemoryArtifactStore
from axc_agent_engine.bundles.default import create_agent, create_host
from axc_agent_engine.extensions.agent import AgentDefinition, AgentResources, AgentScheduling
from axc_agent_engine.extensions.execution import ExecutionServices
from axc_agent_engine.extensions.host import HostServices
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.run_request import RunOptions, RunRequest
from axc_agent_engine.extensions.schema import RuntimeConfig
from axc_agent_engine.extensions.tool import ToolOptions, tool
from axc_agent_engine.plugin_support.concurrency import ExecutionLimiter
from axc_agent_engine.plugins.general.reasoning.react.plugin import ReActPlugin
from axc_agent_engine.plugins.runtime.agent_runtime.agent import Agent
from axc_agent_engine.plugins.runtime.agent_runtime.host import Host
from axc_agent_engine.plugins.runtime.session_runtime.manager import SessionManager
from axc_agent_engine.plugins.runtime.workflow_runtime.workflow.memory_runtime import MemoryWorkflowRuntime
from tests.engine.test_architecture_regressions import Provider


@pytest.mark.parametrize("entry", [Host, Agent, RunRequest.create])
def test_refactored_entrypoints_have_explicit_signatures(entry):
	parameters = signature(entry).parameters.values()
	assert len(parameters) <= 5
	assert not any(p.kind in (Parameter.VAR_POSITIONAL, Parameter.VAR_KEYWORD) for p in parameters)


def test_tool_decorator_exposes_the_complete_declaration_contract():
	parameters = signature(tool).parameters
	assert set(parameters) == {
		"name",
		"description",
		"display_name",
		"display_name_en",
		"capability",
		"risk_level",
		"invocation",
		"availability",
		"loadable",
		"options",
	}
	assert not any(p.kind in (Parameter.VAR_POSITIONAL, Parameter.VAR_KEYWORD) for p in parameters.values())


async def test_shared_host_ports_do_not_share_engine_run_ownership():
	store = InMemoryArtifactStore()
	ports = ExecutionServices(artifact_store=store)
	services = HostServices(artifact_store=store)
	first, second = create_host(services=services), create_host(services=services)
	try:
		assert first._execution_services.artifact_store is store
		assert second._execution_services.artifact_store is store
		assert first._execution_services is not ports
		assert first._run_control is not second._run_control
		assert first.events is not second.events
		assert ports.run_control is ports.event_queue is ports.capabilities is None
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
	agent = create_agent(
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
	assert await agent.run("hello") == "ok"
	await agent.close()


def test_request_context_is_snapshotted_without_mutating_shared_input():
	raw = RunOptions(model_options={"stop": ["END"]}, metadata={"labels": ["initial"]})
	first = RunRequest.create("one", options=raw)
	second = RunRequest.create("two", options=raw)
	first.metadata["labels"].append("changed")
	first.llm_options["stop"].append("STOP")
	assert second.metadata["labels"] == raw.metadata["labels"] == ["initial"]
	assert second.llm_options["stop"] == raw.model_options["stop"] == ["END"]
	assert first.metadata["run_id"] != second.metadata["run_id"]
	assert "run_id" not in raw.metadata
	with pytest.raises(FrozenInstanceError):
		raw.metadata = {}


def test_tool_options_bind_policy_without_changing_callable_defaults():
	from axc_agent_engine.extensions.tool_output import ToolOutput

	@tool(name="lookup", display_name="查询", options=ToolOptions(is_read_only=True, timeout=7, deferred=True))
	async def lookup(query: str, limit: int = 3) -> ToolOutput:
		return ToolOutput.text(f"{query}:{limit}")

	definition = lookup.tool_definition
	assert definition.parameters["required"] == ["query"]
	assert definition.parameters["properties"]["limit"]["default"] == 3
	assert (definition.is_read_only, definition.timeout, definition.deferred) == (True, 7, True)


@pytest.mark.parametrize("entry", [Host, "memory", "simulation"])
def test_old_positional_resources_are_not_reinterpreted(entry):
	from axc_agent_engine.plugins.general.context.memory._support.service import MemoryService
	from axc_agent_engine.sidecar.simulation import SimulationRunner

	call, arguments = (
		(MemoryService, (0.9,))
		if entry == "memory"
		else (SimulationRunner, ({}, object()))
		if entry == "simulation"
		else (Host, (object(),))
	)
	with pytest.raises(TypeError):
		call(*arguments)

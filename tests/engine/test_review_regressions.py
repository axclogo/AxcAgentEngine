"""Review regressions protect mutation and ownership. 复查回归保护写入与所有权。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from axc_agent_engine.extensions import PluginContext
from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.host import HostServices
from axc_agent_engine.extensions.resources import ResourceRegistry
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.general.context.graph.host import InMemoryGraphStore
from axc_agent_engine.plugins.general.context.graph.plugin import GraphPlugin
from axc_agent_engine.plugins.runtime.tool_runtime.tools.registry import ToolRegistry
from axc_agent_engine.sidecar.multi_agent import SimulationAgents, SimulationSession
from axc_agent_engine.sidecar.simulation import AgentProfile, Scenario, SimulationRunner, SimulationScheduling
from tests.tool_host import host_tool_calls as execute_tool_calls
from tests.tooling import declared_tool


@pytest.mark.parametrize("args", [{"name": "Acme", "entity_type": "company"}, {"name": "  "}])
async def test_rejected_entity_does_not_mutate(args):
	store = InMemoryGraphStore()
	plugin = GraphPlugin()
	plugin.initialize(
		{"allowed_entity_types": ["person"]}, PluginContext(resources=ResourceRegistry({"graph.store": store}))
	)
	assert (
		await next(tool for tool in plugin.get_tools() if tool.name == "graph_upsert_entity").execute(args, {})
	).is_error
	assert store.list_entities() == []


@pytest.mark.parametrize("kind,source", [("FORBIDDEN", "Alice"), ("WORKS_AT", " ")])
async def test_rejected_relation_does_not_create_endpoints(kind, source):
	store = InMemoryGraphStore()
	plugin = GraphPlugin()
	plugin.initialize(
		{"allowed_relation_types": ["WORKS_AT"]}, PluginContext(resources=ResourceRegistry({"graph.store": store}))
	)
	assert (
		await next(tool for tool in plugin.get_tools() if tool.name == "graph_upsert_relation").execute(
			{"source": source, "target": "Acme", "relation_type": kind}, {}
		)
	).is_error
	assert store.list_entities() == store.list_relations() == []


@pytest.mark.parametrize("field", ["run_control", "capabilities", "event_queue"])
def test_internal_services_cannot_be_injected(field):
	with pytest.raises(TypeError, match="unexpected keyword"):
		HostServices(**{field: object()})


async def test_custom_wait_task_has_no_task_protocol_dependency():
	execute = AsyncMock(return_value=ToolOutput.text("custom"))
	registry = ToolRegistry()
	registry.register(declared_tool(name="wait_task", display_name="custom", execute=execute))
	result = await execute_tool_calls(
		[{"id": "1", "name": "wait_task", "arguments": {}}], registry, [], ExecutionContext()
	)
	assert result[0].success
	execute.assert_awaited_once()


@pytest.mark.parametrize(
	"error",
	[AssertionError("bug"), OSError("disk"), RuntimeError("resource"), TypeError("bug"), TimeoutError("storage")],
)
@pytest.mark.parametrize("tracks_effects", [True, False])
async def test_fatal_error_propagates_with_any_effect_tracking(error, tracks_effects):
	registry = ToolRegistry()
	registry.register(
		declared_tool(
			name="crash", display_name="crash", execute=AsyncMock(side_effect=error), tracks_effects=tracks_effects
		)
	)
	with pytest.raises(type(error)) as caught:
		await execute_tool_calls([{"id": "1", "name": "crash", "arguments": {}}], registry, [], ExecutionContext())
	assert caught.value is error


async def test_missing_policy_fails_without_looping():
	with pytest.raises(ValueError, match="missing"):
		await SimulationRunner({}).run(
			Scenario(id="test", title="test", agents=[AgentProfile(name="missing")], max_steps=1)
		)


async def test_unknown_selected_actor_fails():
	selector = SimpleNamespace(select=lambda *args: ["unknown"])
	runner = SimulationRunner({"known": object()}, scheduling=SimulationScheduling(actor_selector=selector))
	with pytest.raises(ValueError, match="unknown"):
		await runner.run(Scenario(id="test", title="test"))


def test_false_selector_and_empty_policies_are_preserved():
	class Selector:
		def __bool__(self):
			return False

		def select(self, *args):
			return []

	selector, policies = Selector(), {}
	session = SimulationSession(
		[],
		Scenario(id="test", title="test"),
		scheduling=SimulationScheduling(actor_selector=selector),
		agents_config=SimulationAgents(policies=policies),
	)
	assert session._actor_selector is selector
	assert session._policies is policies


async def test_skill_artifact_failure_propagates():
	from axc_agent_engine.host import SkillPlugin
	from axc_agent_engine.plugins.general.integration.skill.plugin import ResolvedSkillScript, SkillScriptPresenter

	error = OSError("artifact disk failed")
	store = SimpleNamespace(write_text=AsyncMock(side_effect=error))
	skill = SkillPlugin()
	skill._resolve_script_request = AsyncMock(
		return_value=ResolvedSkillScript({}, "/unused", "/unused/script.py", "python")
	)
	skill._script_command_runner = SimpleNamespace(
		run=AsyncMock(
			return_value=SimpleNamespace(
				exit_code=0, timed_out=False, stdout="large output", stderr="", stdout_path="", stderr_path=""
			)
		)
	)
	skill._script_presenter = SkillScriptPresenter(PluginContext(artifact_store=store), 1)
	with pytest.raises(OSError) as caught:
		await skill._tool_run_script({"skill_name": "demo", "script_name": "script.py"}, {})
	assert caught.value is error


@pytest.mark.parametrize("timeout", [float("nan"), float("inf"), -1])
async def test_invalid_declared_timeout_fails_before_execution(timeout):
	execute = AsyncMock(return_value=ToolOutput.text("unused"))
	registry = ToolRegistry()
	registry.register(
		declared_tool(name="test", display_name="test", execute=execute, orchestration_timeout=lambda args: timeout)
	)
	with pytest.raises(ValueError, match="finite and nonnegative"):
		await execute_tool_calls([{"id": "1", "name": "test", "arguments": {}}], registry, [], ExecutionContext())
	execute.assert_not_awaited()

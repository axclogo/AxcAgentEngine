"""Run actual Agents through empty-sized public context callbacks. 通过空 Sized 公共上下文回调运行真实 Agent。"""

import json

import pytest

from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.host import (
	AgentModels,
	HostServices,
	InMemoryCheckpointStore,
	PluginRegistry,
	ReActPlugin,
	create_host,
)
from axc_agent_engine.sidecar.eval import EvalCase, EvalRunContext, EvalRunner
from axc_agent_engine.sidecar.simulation import AgentPolicyAdapter, Scenario, SimulationRunContext, SimulationRunner
from tests.docs.models import ScriptedModel


class SizedCallback:
	def __init__(self, callback):
		self.callback = callback
		self.calls = []

	def __len__(self):
		return len(self.calls)

	def __call__(self, *args):
		self.calls.append(args)
		return self.callback(*args)


@pytest.fixture
async def runtime(tmp_path):
	path = tmp_path / "worker.yaml"
	path.write_text("name: worker\nplugins:\n  react: {enabled: true}\n")
	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	store, model = InMemoryCheckpointStore(), ScriptedModel([])
	host = create_host(plugin_registry=registry, services=HostServices(checkpoint_store=store))
	try:
		await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
		yield host, model, store
	finally:
		await host.close()


def option_values(prefix):
	return {"run_id": f"{prefix}-case", "stream": False, "model_options": {"temperature": 0.37}}


def metadata_values(prefix):
	return {"tenant_id": f"{prefix}-tenant", "user_id": f"{prefix}-user"}


async def assert_context_reached_execution(model, store, prefix):
	assert len(model.requests) == 1 and model.requests[0][2]["temperature"] == 0.37
	checkpoint = await store.get_latest_checkpoint(f"{prefix}-case")
	assert checkpoint.state["owner"] == metadata_values(prefix)


@pytest.mark.parametrize("slot", ["getter", "options", "metadata"])
async def test_eval_context_calls_empty_sized_providers_and_persists_attribution(runtime, slot):
	host, model, store = runtime
	model.replies.append("42")
	callbacks = {
		"getter": host.find_agent,
		"options": lambda case, index: option_values("eval"),
		"metadata": lambda case, index: metadata_values("eval"),
	}
	selected = SizedCallback(callbacks[slot])
	assert not selected
	callbacks[slot] = selected
	context = PluginContext(agent_getter=callbacks["getter"])
	results = await EvalRunner(context, "worker").run_cases(
		[EvalCase(input="Compute the answer", expected_output="42", case_id="answer")],
		context=EvalRunContext(case_run_options=callbacks["options"], case_metadata=callbacks["metadata"]),
	)
	assert len(results) == 1 and results[0].actual_output == "42" and results[0].score == 1
	assert len(selected.calls) == 1
	await assert_context_reached_execution(model, store, "eval")


@pytest.mark.parametrize("slot", ["lister", "options", "metadata"])
async def test_simulation_context_calls_empty_sized_providers_and_changes_world(runtime, slot):
	host, model, store = runtime
	model.replies.append(
		json.dumps({"type": "decide", "intent": "approve", "parameters": {"variables_changed": {"approved": True}}})
	)
	callbacks = {
		"lister": host.list_agents,
		"options": lambda actor, index: option_values("simulation"),
		"metadata": lambda actor, index: metadata_values("simulation"),
	}
	selected = SizedCallback(callbacks[slot])
	assert not selected
	callbacks[slot] = selected
	context = PluginContext(agent_lister=callbacks["lister"])
	policies = {agent.name: AgentPolicyAdapter(agent) for agent in context.list_agents()}
	report = await SimulationRunner(policies).run(
		Scenario(id="approval", title="Approval", max_steps=1),
		context=SimulationRunContext(actor_run_options=callbacks["options"], actor_metadata=callbacks["metadata"]),
	)
	assert report.error == "" and report.final_state.variables == {"approved": True}
	assert len(report.timeline) == 1 and len(selected.calls) == 1
	await assert_context_reached_execution(model, store, "simulation")

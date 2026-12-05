import pytest

from axc_agent_engine.adapters.storage.checkpoints import InMemoryCheckpointStore
from axc_agent_engine.extensions.schema import StepStatus
from axc_agent_engine.plugins.general.reasoning.por.planning.checkpointing import (
	plan_from_state,
	plan_to_state,
)
from axc_agent_engine.plugins.general.reasoning.por.planning.planner import Plan, PlanStep


def test_plan_checkpoint_roundtrip():
	plan = Plan(goal="ship", steps=[PlanStep(step_id=1, description="build", status=StepStatus.RUNNING)])
	state = plan_to_state(plan, current_step_id=1, phase="step_start")
	restored = plan_from_state(state)
	assert restored is not None
	assert restored.goal == "ship"
	assert restored.steps[0].status == StepStatus.RUNNING
	assert state["phase"] == "step_start"
	assert state["cursor"]["current_step_id"] == 1


@pytest.mark.parametrize(
	("field", "value"),
	[
		("depends_on", None),
		("depends_on", False),
		("depends_on", "1,2"),
		("tools_needed", ""),
		("tools_needed", {}),
		("tools_needed", [1]),
	],
)
def test_plan_restore_rejects_malformed_step_lists(field, value):
	from axc_agent_engine.extensions.errors import SchemaError
	from axc_agent_engine.plugins.general.reasoning.por.planning.checkpointing import plan_from_state

	step = {"step_id": 1, "description": "inspect", field: value}
	with pytest.raises(SchemaError):
		plan_from_state({"payload": {"plan": {"goal": "review", "steps": [step]}}})


class SizedCheckpointStore(InMemoryCheckpointStore):
	def __len__(self):
		return self.get_stats().checkpoints


async def test_host_por_records_complete_context_and_replays_after_restart(tmp_path):
	from axc_agent_engine.host import AgentModels, HostServices, RunOptions, create_host
	from tests.docs.models import ScriptedModel
	from tests.models import ObservationProvider

	store = SizedCheckpointStore()
	path = tmp_path / "agent.yaml"
	path.write_text("name: planner\nsystem_prompt: preserved\nruntime:\n  strategy: por\n")
	model = ScriptedModel(
		[
			'{"goal":"ship","steps":[{"step_id":1,"description":"build"}]}',
			"step completed",
			"final summary",
		]
	)
	host = create_host(services=HostServices(checkpoint_store=store))
	try:
		agent = await host.load_agent_template(path).instantiate(
			models=AgentModels(default=model, utility=ObservationProvider())
		)
		assert await agent.run("ship", options=RunOptions(run_id="plan")) == "final summary"
		checkpoints = await store.list_checkpoints("plan")
		finalized = next(cp for cp in checkpoints if cp.state.get("phase") == "finalize")
		assert finalized.state["system_prompt"] == "preserved"
		assert finalized.state["strategy"] == "por"
		assert plan_from_state(finalized.state["strategy_state"]).steps[0].status == StepStatus.DONE
	finally:
		await host.close()
	assert not model.closed
	host = create_host(services=HostServices(checkpoint_store=store))
	try:
		replay = await host.load_agent_template(path).instantiate(models=AgentModels(default=ScriptedModel([])))
		assert await replay.resume_run("plan") == "final summary"
	finally:
		await host.close()

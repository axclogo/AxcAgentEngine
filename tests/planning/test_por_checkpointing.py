import pytest

from axc_agent_engine.adapters.storage.checkpoints import InMemoryCheckpointStore
from axc_agent_engine.extensions.schema import StepStatus
from axc_agent_engine.plugins.general.reasoning.por.planning.checkpointing import (
	PlanCheckpointCursor,
	plan_from_state,
	save_plan_checkpoint,
)
from axc_agent_engine.plugins.general.reasoning.por.planning.planner import Plan, PlanStep


@pytest.mark.asyncio
async def test_plan_checkpoint_roundtrip():
	store = InMemoryCheckpointStore()
	plan = Plan(goal="ship", steps=[PlanStep(step_id=1, description="build", status=StepStatus.RUNNING)])
	await save_plan_checkpoint(
		store=store,
		plan=plan,
		metadata={"phase": "step_start"},
		cursor=PlanCheckpointCursor(run_id="run1", sequence=1, current_step_id=1),
	)
	checkpoint = await store.find_latest_checkpoint("run1")
	restored = plan_from_state(checkpoint.state)
	assert restored is not None
	assert restored.goal == "ship"
	assert restored.steps[0].status == StepStatus.RUNNING
	assert checkpoint.state["phase"] == "step_start"
	assert "plan" not in checkpoint.state
	assert "current_step_id" not in checkpoint.state
	assert checkpoint.metadata["phase"] == "step_start"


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


async def test_standalone_por_records_and_restores_plan_in_initially_empty_store():
	from axc_agent_engine.bundles.default import create_runtime_kernel
	from axc_agent_engine.extensions.execution import ExecutionConfig, ExecutionContext, ExecutionServices
	from axc_agent_engine.extensions.runtime_services import (
		MESSAGE_STORE_FACTORY,
		MODEL_CALLER_FACTORY,
		TOOL_REGISTRY_FACTORY,
	)
	from axc_agent_engine.plugins.general.reasoning.por.planning.por_runner import PORRunner
	from axc_agent_engine.plugins.general.reasoning.por.planning.runtime import PlanRuntime
	from axc_agent_engine.plugins.runtime.agent_runtime.plugin_manager import PluginManager
	from tests.docs.models import ScriptedModel
	from tests.models import ObservationProvider

	store = SizedCheckpointStore()
	kernel = create_runtime_kernel()
	hooks = PluginManager([])
	ctx = ExecutionContext(
		config=ExecutionConfig(stream=False, max_rounds=8),
		services=ExecutionServices(checkpoint_store=store, capabilities=kernel.scope),
	)
	ctx.state.metadata["run_id"] = "plan"
	ctx.utility_model = ObservationProvider()
	model = ScriptedModel(["step completed", "final summary"])
	runtime = PlanRuntime(
		llm_caller=kernel.scope.require(MODEL_CALLER_FACTORY)(model, None, hooks),
		message_store=kernel.scope.require(MESSAGE_STORE_FACTORY)(),
		registry=kernel.scope.require(TOOL_REGISTRY_FACTORY)(),
		plugin_manager=hooks,
		ctx=ctx,
	)
	try:
		plan = Plan(goal="ship", steps=[PlanStep(step_id=1, description="build")])
		events = [event async for event in PORRunner(runtime).run(plan, "ship")]
		assert events[-1].content == "final summary"
		checkpoint = await store.get_latest_checkpoint("plan")
		assert checkpoint.state["phase"] == "finalize"
		restored = plan_from_state(checkpoint.state)
		assert restored.steps[0].status == StepStatus.DONE
	finally:
		await kernel.close()

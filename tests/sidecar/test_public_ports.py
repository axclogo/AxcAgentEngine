"""Exercise public extension ports with real simulation transitions. 使用公开扩展契约执行真实仿真状态转换。"""

from axc_agent_engine.sidecar.multi_agent import (
	AllParallelScheduler,
	CausalChainStop,
	DebateScheduler,
	GoalReachedStop,
	MaxRoundsStop,
	RoundRobinScheduler,
	Scheduler,
	SchedulerActorSelector,
	SharedContext,
	SupervisorCommand,
)
from axc_agent_engine.sidecar.multi_agent import (
	StopCondition as DiscussionStop,
)
from axc_agent_engine.sidecar.simulation import (
	SIMULATION_MODE_ADAPTERS,
	ActorSelector,
	AgentAction,
	AgentPolicy,
	AgentProfile,
	AllActorsSelector,
	DefaultEnvironment,
	DefaultEvaluator,
	DefaultObservationBuilder,
	Environment,
	Evaluator,
	MaxStepsStopCondition,
	Observation,
	ObservationBuilder,
	RoundRobinActorSelector,
	Scenario,
	Scorecard,
	ScriptedPolicy,
	SimulationModeAdapter,
	SimulationRunner,
	SimulationScheduling,
	SimulationStep,
	SimulationWorld,
	StateDelta,
	StopCondition,
	WorldState,
)
from tests.docs.models import ScriptedModel


async def test_public_simulation_ports_build_and_apply_a_step():
	scenario = Scenario(id="s", title="Public ports", agents=[AgentProfile(name="a")], max_steps=1)
	state = WorldState()
	builder: ObservationBuilder = DefaultObservationBuilder()
	observation: Observation = builder.build(state, "a", scenario)
	policy: AgentPolicy = ScriptedPolicy("a", [AgentAction(actor="a", intent="inspect")])
	action = await policy.act(observation, scenario, {}, {})
	environment: Environment = DefaultEnvironment()
	delta: StateDelta = await environment.apply(state, action, scenario)
	assert state.apply_delta(delta) is state and state.step == 1
	evaluator: Evaluator = DefaultEvaluator()
	score: Scorecard = await evaluator.evaluate(state, action, delta, scenario)
	assert score is not None and state.facts
	selector: ActorSelector = RoundRobinActorSelector()
	stop: StopCondition = MaxStepsStopCondition()
	runner = SimulationRunner(
		policies={"a": ScriptedPolicy("a", [action])},
		world=SimulationWorld(environment=environment, observation_builder=builder, evaluator=evaluator),
		scheduling=SimulationScheduling(actor_selector=selector, stop_condition=stop),
	)
	report = await runner.run(scenario)
	step: SimulationStep = report.timeline[0]
	assert step.delta == delta and report.final_state.step == 1
	assert AllActorsSelector().select(state, [], scenario, ["a", "b"]) == ["a", "b"]
	adapter: SimulationModeAdapter = SIMULATION_MODE_ADAPTERS["sandbox"]
	assert adapter.build_scenario("public scenario").title


async def test_public_schedulers_and_semantic_stops_keep_host_decisions():
	agents = [AgentProfile(name="a"), AgentProfile(name="b")]
	ctx = SharedContext(topic="delivery")
	ctx.add_message("a", "Delivery checked", 0)
	scheduler: Scheduler = RoundRobinScheduler()
	assert scheduler.select_speakers(ctx, agents, 1) == [agents[1]]
	assert scheduler.steps_per_round(agents) == 2
	assert AllParallelScheduler().select_speakers(ctx, agents, 0) == agents
	debate = DebateScheduler(agents)
	assert debate.select_speakers(ctx, agents, 0) == [agents[0]]
	assert debate.select_speakers(ctx, agents, 1) == [agents[1]]
	selector = SchedulerActorSelector(agents, scheduler=scheduler)
	assert selector.select(WorldState(), [], Scenario(id="s", title="s"), ["a", "b"]) == ["a"]
	stop: DiscussionStop = MaxRoundsStop(1)
	assert (await stop.should_stop(ctx, 1))[0]
	for implementation, reply in [(CausalChainStop, "COMPLETE"), (GoalReachedStop, "REACHED")]:
		model = ScriptedModel([reply])
		assert (await implementation(model, check_interval=1).should_stop(ctx, 1))[0]
		assert "Delivery checked" in model.requests[0][0][0]["content"]
	command = SupervisorCommand(action="assign", agent_name="a", objective="deliver")
	assert command.model_dump()["agent_name"] == "a"

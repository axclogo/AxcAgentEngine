"""Simulation phases retain state and resource boundaries. 仿真阶段保留状态与资源边界。"""

import asyncio

import pytest

from axc_agent_engine.sidecar.simulation import (
	AgentProfile,
	Scenario,
	SimulationEventType,
	SimulationRunner,
	SimulationScheduling,
	SimulationWorld,
)
from axc_agent_engine.sidecar.simulation.defaults import DefaultEnvironment


async def test_false_valued_world_port_is_not_replaced():
	class Environment(DefaultEnvironment):
		def __bool__(self):
			return False

	environment = Environment()
	runner = SimulationRunner({}, world=SimulationWorld(environment=environment), scheduling=SimulationScheduling())
	assert runner._environment is environment
	assert (await runner.run(Scenario(id="empty", title="empty"))).timeline == []


async def test_cancellation_during_actor_action_does_not_commit_a_partial_step():
	entered, closed = asyncio.Event(), asyncio.Event()

	class Policy:
		async def act(self, *args):
			try:
				entered.set()
				await asyncio.Event().wait()
			finally:
				closed.set()

	scenario = Scenario(id="cancel", title="cancel", agents=[AgentProfile(name="actor")], max_steps=1)
	runner = SimulationRunner({"actor": Policy()})
	events = []

	async def consume():
		async for event in runner.stream(scenario):
			events.append(event)

	operation = asyncio.create_task(consume())
	await entered.wait()
	operation.cancel()
	with pytest.raises(asyncio.CancelledError):
		await operation
	assert closed.is_set()
	assert not any(event.type in {SimulationEventType.STEP_COMPLETED, SimulationEventType.DONE} for event in events)
	assert scenario.initial_state.step == 0


async def test_unexpected_policy_defect_propagates_without_a_success_report():
	class Policy:
		async def act(self, *args):
			raise AssertionError("policy invariant")

	runner = SimulationRunner({"actor": Policy()})
	scenario = Scenario(id="invalid", title="invalid", agents=[AgentProfile(name="actor")])
	with pytest.raises(AssertionError, match="policy invariant"):
		await runner.run(scenario)

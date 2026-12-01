"""Simulation session that bridges multi-agent orchestration and simulation state.
连接多 Agent 编排和仿真状态的仿真会话。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from axc_agent_engine.sidecar.multi_agent.scheduler.round_robin import RoundRobinScheduler
from axc_agent_engine.sidecar.multi_agent.shared_context import SharedContext
from axc_agent_engine.sidecar.simulation.adapters import AgentPolicyAdapter
from axc_agent_engine.sidecar.simulation.interfaces import (
	AgentPolicy,
)
from axc_agent_engine.sidecar.simulation.models import Scenario, SimulationReport, SimulationStep, WorldState
from axc_agent_engine.sidecar.simulation.runner import SimulationRunner, SimulationScheduling, SimulationWorld


class SchedulerActorSelector:
	"""Adapt an existing multi-agent Scheduler to the simulation ActorSelector interface.
	把现有多 Agent Scheduler 适配到仿真 ActorSelector 接口。"""

	def __init__(self, agents: list[Any], scheduler: Any | None = None, topic: str = "") -> None:
		self._agents = list(agents)
		self._agent_by_name = {agent.name: agent for agent in agents}
		self._scheduler = RoundRobinScheduler() if scheduler is None else scheduler
		self._shared = SharedContext(topic=topic)

	def select(
		self, state: WorldState, timeline: list[SimulationStep], scenario: Scenario, actors: list[str]
	) -> list[str]:
		available_agents = [self._agent_by_name[name] for name in actors if name in self._agent_by_name]
		selected = self._scheduler.select_speakers(self._shared, available_agents, len(timeline))
		return [agent.name for agent in selected]

	def record(self, step: SimulationStep) -> None:
		"""Record applied actions into SharedContext so schedulers can select the next actor.
		把已应用动作记录到 SharedContext，供 scheduler 选择下一步。"""
		self._shared.add_message(
			step.actor,
			f"{step.action.type}: {step.action.intent}",
			step.step_id,
		)


@dataclass(frozen=True)
class SimulationAgents:
	"""Agent adapters, scheduler and conversation identity. Agent 适配器、调度器与会话标识。"""

	policies: dict[str, AgentPolicy] | None = None
	scheduler: Any | None = None
	session_id: str = ""


class SimulationSession:
	"""Run a structured simulation using existing Agent objects.
	使用现有 Agent 对象运行结构化仿真。

	        不同于 MultiAgentSession，本会话通过 AgentAction -> Environment -> StateDelta 推进 WorldState。
	        Unlike MultiAgentSession, this session advances a WorldState through
	        AgentAction -> Environment -> StateDelta.

	        现有 scheduler 仍可选择下一个行动的 Agent。
	        Existing schedulers can still choose which agent acts next."""

	def __init__(
		self,
		agents: list[Any],
		scenario: Scenario,
		*,
		world: SimulationWorld | None = None,
		scheduling: SimulationScheduling | None = None,
		agents_config: SimulationAgents | None = None,
	) -> None:
		agents_config = agents_config if agents_config is not None else SimulationAgents()
		scheduling = scheduling if scheduling is not None else SimulationScheduling()
		world = world if world is not None else SimulationWorld()
		self._agents = list(agents)
		self._scenario = scenario
		self._scheduler_selector = (
			None
			if scheduling.actor_selector is not None
			else SchedulerActorSelector(
				self._agents,
				scheduler=agents_config.scheduler,
				topic=scenario.title,
			)
		)
		self._actor_selector = (
			self._scheduler_selector if scheduling.actor_selector is None else scheduling.actor_selector
		)
		self._policies = agents_config.policies
		if self._policies is None:
			self._policies = {
				agent.name: AgentPolicyAdapter(agent, session_id=agents_config.session_id) for agent in self._agents
			}
		self._runner = SimulationRunner(
			policies=self._policies,
			world=world,
			scheduling=SimulationScheduling(
				stop_condition=scheduling.stop_condition, actor_selector=self._actor_selector
			),
		)

	async def run(self, initial_state: WorldState | None = None) -> SimulationReport:
		return await self._runner.run(self._scenario, initial_state=initial_state)

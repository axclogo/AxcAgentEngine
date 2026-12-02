"""Simulation runner.
仿真运行器。"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

from axc_agent_engine.extensions.run_context import call_context_factory, dict_or_empty, sync_run_id
from axc_agent_engine.plugin_support.streams import managed_stream
from axc_agent_engine.sidecar.simulation.defaults import (
	DefaultEnvironment,
	DefaultEvaluator,
	DefaultObservationBuilder,
	MaxStepsStopCondition,
	RoundRobinActorSelector,
)
from axc_agent_engine.sidecar.simulation.interfaces import (
	ActorSelector,
	AgentPolicy,
	Environment,
	Evaluator,
	ObservationBuilder,
	StopCondition,
)
from axc_agent_engine.sidecar.simulation.models import (
	Scenario,
	SimulationEvent,
	SimulationEventType,
	SimulationReport,
	SimulationStep,
	WorldState,
)
from axc_agent_engine.sidecar.simulation.report import SimulationReportGenerator, apply_generated_report

ActorContextFactory = Callable[[str, int], dict]


class SimulationReportBuilder:
	"""Builds deterministic reports from simulation state.
	根据仿真状态构建确定性报告。"""

	def build(
		self,
		scenario: Scenario,
		state: WorldState,
		timeline: list[SimulationStep],
		summary: str,
		error: str = "",
	) -> SimulationReport:
		last_score = timeline[-1].scorecard if timeline else None
		success = bool(last_score.scenario_success) if last_score else False
		metrics = {
			"steps": len(timeline),
			"final_world_step": state.step,
			"max_risk": max(state.risks.values()) if state.risks else 0.0,
		}
		if last_score:
			metrics["last_goal_progress"] = last_score.goal_progress
			metrics["last_confidence"] = last_score.confidence
		return SimulationReport(
			scenario_id=scenario.id,
			title=scenario.title,
			final_state=state,
			timeline=timeline,
			summary=summary,
			success=success,
			error=error,
			metrics=metrics,
		)


@dataclass(frozen=True)
class SimulationProgress:
	"""One simulation world and its causal history. 单次仿真世界及因果历史。"""

	state: WorldState
	scenario: Scenario
	timeline: list[SimulationStep]


class SimulationStepWorker:
	"""Runs one actor step through observe, act, apply, and evaluate.
	按 observe、act、apply、evaluate 流程运行一个 actor 步骤。"""

	def __init__(
		self,
		observation_builder: ObservationBuilder,
		environment: Environment,
		evaluator: Evaluator,
		branch_id: str,
	) -> None:
		self._observation_builder = observation_builder
		self._environment = environment
		self._evaluator = evaluator
		self._branch_id = branch_id

	async def run(
		self,
		actor: str,
		policy: AgentPolicy,
		run_options: dict[str, Any],
		metadata: dict[str, Any],
		*,
		world: SimulationProgress,
	) -> SimulationStep:
		observation = self._observation_builder.build(world.state, actor, world.scenario)
		action = await policy.act(observation, world.scenario, run_options, metadata)
		delta = await self._environment.apply(world.state, action, world.scenario)
		scorecard = await self._evaluator.evaluate(world.state, action, delta, world.scenario)
		return SimulationStep(
			step_id=len(world.timeline) + 1,
			branch_id=self._branch_id,
			actor=actor,
			observation=observation,
			action=action,
			delta=delta,
			scorecard=scorecard,
		)


@dataclass(frozen=True)
class SimulationWorld:
	"""World transition, observation and evaluation ports. 世界转换、观察与评估端口。"""

	environment: Environment | None = None
	observation_builder: ObservationBuilder | None = None
	evaluator: Evaluator | None = None


@dataclass(frozen=True)
class SimulationScheduling:
	"""Actor selection and termination policy. 行动者选择与终止策略。"""

	stop_condition: StopCondition | None = None
	actor_selector: ActorSelector | None = None


@dataclass(frozen=True)
class SimulationRunContext:
	"""Run attribution and per-actor context factories. 运行归属与逐行动者上下文工厂。"""

	run_options: dict | None = None
	metadata: dict | None = None
	actor_run_options: ActorContextFactory | None = None
	actor_metadata: ActorContextFactory | None = None


class SimulationRunner:
	"""Runs a scenario through structured observation, action, delta, and scoring.
	按结构化 observation、action、delta 和 scoring 运行一个场景。

	        运行器不依赖 Engine、Agent、Executor 或 MultiAgentSession。
	        The runner does not depend on Engine, Agent, Executor, or MultiAgentSession.

	        这些系统后续可以提供 AgentPolicy adapter，而无需改动该内核。
	        Those systems can provide AgentPolicy adapters later without changing this
	        kernel."""

	def __init__(
		self,
		policies: dict[str, AgentPolicy],
		*,
		report_generator: SimulationReportGenerator | None = None,
		branch_id: str = "main",
		world: SimulationWorld | None = None,
		scheduling: SimulationScheduling | None = None,
	) -> None:
		scheduling = scheduling if scheduling is not None else SimulationScheduling()
		world = world if world is not None else SimulationWorld()
		self._policies = policies
		self._environment = DefaultEnvironment() if world.environment is None else world.environment
		self._observation_builder = (
			DefaultObservationBuilder() if world.observation_builder is None else world.observation_builder
		)
		self._evaluator = DefaultEvaluator() if world.evaluator is None else world.evaluator
		self._stop_condition = (
			MaxStepsStopCondition() if scheduling.stop_condition is None else scheduling.stop_condition
		)
		self._actor_selector = (
			RoundRobinActorSelector() if scheduling.actor_selector is None else scheduling.actor_selector
		)
		self._report_generator = report_generator
		self._branch_id = branch_id
		self._report_builder = SimulationReportBuilder()
		self._step_worker = SimulationStepWorker(
			self._observation_builder,
			self._environment,
			self._evaluator,
			self._branch_id,
		)

	async def run(
		self,
		scenario: Scenario,
		initial_state: WorldState | None = None,
		*,
		context: SimulationRunContext | None = None,
	) -> SimulationReport:
		"""Run the scenario until the stop condition triggers and return its report.
		运行场景直到停止条件触发，并返回报告。"""
		context = context if context is not None else SimulationRunContext()
		report: SimulationReport | None = None
		async for event in self.stream(
			scenario=scenario,
			initial_state=initial_state,
			context=context,
		):
			if event.report is not None:
				report = event.report
		if report is None:
			state = initial_state.clone() if initial_state else scenario.initial_state.clone()
			return await self._finalize_report(
				self._build_report(scenario, state, [], "Simulation ended without report", error="missing_report")
			)
		return report

	async def stream(
		self,
		scenario: Scenario,
		initial_state: WorldState | None = None,
		*,
		context: SimulationRunContext | None = None,
	) -> AsyncIterator[SimulationEvent]:
		"""Select actors and stop only at an observed boundary. 选择行动者并仅在观测边界终止。"""
		context = context if context is not None else SimulationRunContext()
		world = SimulationProgress(
			initial_state.clone() if initial_state else scenario.initial_state.clone(), scenario, []
		)
		actor_context = ActorRunContext(
			dict_or_empty(context.run_options, "run_options"),
			dict_or_empty(context.metadata, "metadata"),
			context.actor_run_options,
			context.actor_metadata,
		)
		yield SimulationEvent.start(scenario)
		actors = [agent.name for agent in scenario.agents] or list(self._policies)
		self._validate_actors(actors)
		if not actors:
			yield await self._done(world, "No actors configured")
			return
		while True:
			stop, reason = self._stop_condition.should_stop(world.state, world.timeline, scenario)
			if stop:
				yield await self._done(world, reason)
				return
			selected = self._actor_selector.select(world.state, world.timeline, scenario, actors)
			self._validate_actors(selected)
			if not selected:
				yield await self._done(world, "No actors selected")
				return
			yield SimulationEvent(
				type=SimulationEventType.ACTOR_SELECTED, content=", ".join(selected), metadata={"actors": selected}
			)
			async with managed_stream(self._run_actors(selected, world, actor_context)) as events:
				async for event in events:
					yield event
					if event.report is not None:
						return

	def _validate_actors(self, actors: list[str]) -> None:
		missing = [actor for actor in actors if self._policies.get(actor) is None]
		if missing:
			raise ValueError(f"Missing simulation policies: {missing}")

	async def _run_actors(
		self, actors: list[str], world: SimulationProgress, context: ActorRunContext
	) -> AsyncIterator[SimulationEvent]:
		for actor in actors:
			policy = self._policies[actor]
			async with managed_stream(self._actor_step(actor, policy, world, context)) as events:
				async for event in events:
					yield event
					if event.report is not None:
						return
			stop, reason = self._stop_condition.should_stop(world.state, world.timeline, world.scenario)
			if stop:
				yield await self._done(world, reason)
				return

	async def _actor_step(
		self, actor: str, policy: AgentPolicy, world: SimulationProgress, context: ActorRunContext
	) -> AsyncIterator[SimulationEvent]:
		options, metadata = _actor_request_context(actor, len(world.timeline), world.scenario, context=context)
		try:
			yield SimulationEvent(
				type=SimulationEventType.STEP_STARTED,
				content=actor,
				metadata={"actor": actor, "next_step_id": len(world.timeline) + 1},
			)
			step = await self._step_worker.run(actor, policy, options, metadata, world=world)
		except (OSError, RuntimeError, ValueError, TypeError) as exc:
			logging.getLogger(__name__).exception("Agent execution failed")
			message = f"Simulation step failed for actor '{actor}': {exc}"
			report = await self._finalize_report(
				self._build_report(world.scenario, world.state, world.timeline, message, error=str(exc))
			)
			yield SimulationEvent.error(message, {"actor": actor, "error_type": type(exc).__name__})
			yield SimulationEvent.done(report)
			return
		world.timeline.append(step)
		record = getattr(self._actor_selector, "record", None)
		if callable(record):
			record(step)
		world.state.apply_delta(step.delta)
		yield SimulationEvent(
			type=SimulationEventType.STEP_COMPLETED,
			content=step.action.intent,
			step=step,
			metadata={"actor": actor, "world_step": world.state.step},
		)

	async def _done(self, world: SimulationProgress, reason: str) -> SimulationEvent:
		report = self._build_report(world.scenario, world.state, world.timeline, reason)
		return SimulationEvent.done(await self._finalize_report(report))

	def _build_report(
		self,
		scenario: Scenario,
		state: WorldState,
		timeline: list[SimulationStep],
		summary: str,
		error: str = "",
	) -> SimulationReport:
		return self._report_builder.build(scenario, state, timeline, summary, error)

	async def _finalize_report(self, report: SimulationReport) -> SimulationReport:
		if self._report_generator is None:
			return report
		generated = await self._report_generator.generate(report)
		return apply_generated_report(report, generated)


@dataclass(frozen=True)
class ActorRunContext:
	"""Normalized options and actor-specific factories. 规范化选项与行动者工厂。"""

	base_run_options: dict
	base_metadata: dict
	actor_run_options: ActorContextFactory | None
	actor_metadata: ActorContextFactory | None


def _actor_request_context(
	actor: str, index: int, scenario: Scenario, *, context: ActorRunContext
) -> tuple[dict[str, Any], dict[str, Any]]:
	options = {
		**context.base_run_options,
		**call_context_factory(context.actor_run_options, "actor_run_options", actor, index),
	}
	metadata = {
		**context.base_metadata,
		"sidecar": "simulation",
		"simulation_scenario_id": scenario.id,
		"simulation_actor": actor,
		"simulation_step_index": index,
		**call_context_factory(context.actor_metadata, "actor_metadata", actor, index),
	}
	sync_run_id(options, metadata)
	return options, metadata

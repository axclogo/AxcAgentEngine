"""Official POR strategy and automatic handoff. 官方 POR 策略和自动路由。"""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator
from pathlib import Path
from typing import TYPE_CHECKING

from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema
from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.extensions.errors import LLMError
from axc_agent_engine.extensions.events import Event
from axc_agent_engine.extensions.execution_hooks import current_execution_hooks
from axc_agent_engine.extensions.model_calls import AUXILIARY_MODEL
from axc_agent_engine.extensions.runtime_services import (
	MESSAGE_STORE_FACTORY,
	MODEL_RUN,
	REACT_LOOP_FACTORY,
	REACT_STEP_FACTORY,
)
from axc_agent_engine.extensions.strategy import ExecutionStrategyPlugin, StrategyRuntime
from axc_agent_engine.kernel import load_manifest
from axc_agent_engine.plugin_support.streams import managed_stream
from axc_agent_engine.plugins.general.reasoning.por.planning.planning_service import PlanningService
from axc_agent_engine.plugins.general.reasoning.por.planning.router import TransactionRouter
from axc_agent_engine.plugins.general.reasoning.por.planning.runtime import DEFAULT_PARALLEL_STEPS, PlanRuntime

if TYPE_CHECKING:
	from axc_agent_engine.plugins.general.reasoning.por.planning.planner import Plan
	from axc_agent_engine.plugins.general.reasoning.por.planning.por_runner import PORRunner


class PORLoop:
	def __init__(self, runtime: StrategyRuntime, mode: str, max_parallel_steps: int) -> None:
		self.runtime = runtime
		self.router = TransactionRouter(mode)
		self.max_parallel_steps = max_parallel_steps
		self.react = runtime.context.services.require(REACT_LOOP_FACTORY)(runtime, handoff=self._handoff)

	def _new_por_runner(self) -> PORRunner:
		from axc_agent_engine.plugins.general.reasoning.por.planning.por_runner import PORRunner

		runtime = self.runtime
		return PORRunner(
			PlanRuntime(
				llm_caller=runtime.model_caller,
				message_store=runtime.messages,
				registry=runtime.tools,
				plugin_manager=runtime.hooks,
				ctx=runtime.context,
				checkpoint=runtime.checkpoint,
				max_parallel_steps=self.max_parallel_steps,
			)
		)

	def _enter_por_mode(self, plan: Plan, user_message: str) -> AsyncIterator[Event]:
		return self._new_por_runner().run(plan, user_message)

	async def run(self, message: str, state: dict | None) -> AsyncGenerator[Event, None]:
		events: AsyncIterator[Event]
		extension = current_execution_hooks().select_loop("por", self.runtime, {"mode": self.router.mode})
		if extension is not None:
			events = extension.run(message, state)
		elif state == {"phase": "react"}:
			events = self.react.run(message, None)
		elif state is not None:
			run_id = self.runtime.context.state.metadata["run_id"]
			events = self._new_por_runner().run_from_checkpoint_state(state, message, run_id=run_id)
		elif self.router.mode == "por_first":
			try:
				plan = await PlanningService.generate_plan(self.runtime.model_caller, self.runtime.context, message)
			except (LLMError, RuntimeError) as e:
				await self.runtime.hooks.on_error(self.runtime.context, e)
				yield Event.error(str(e))
				return
			events = self._enter_por_mode(plan, message)
		else:
			events = self.react.run(message, None)
		async with managed_stream(events):
			async for event in events:
				yield event

	def _handoff(self, message: dict, user_message: str) -> AsyncIterator[Event] | None:
		plan = self.router.route(message).plan
		return self._enter_por_mode(plan, user_message) if plan is not None else None


class PORPlugin(ExecutionStrategyPlugin):
	defer_resume_input = True
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	services = (
		REACT_LOOP_FACTORY,
		REACT_STEP_FACTORY,
		MESSAGE_STORE_FACTORY,
		MODEL_RUN,
		AUXILIARY_MODEL,
	)
	tool_declarations = ()
	capability_declarations = ()
	config_schema = config_schema(
		manifest.id,
		manifest.name,
		manifest.description,
		[
			PluginConfigField(
				key="mode",
				label="路由模式",
				type="string",
				description="先规划或在模型输出计划时切换。",
				label_en="Routing mode",
				default="por_first",
				enum=["por_first", "auto"],
			),
			PluginConfigField(
				key="max_parallel_steps",
				label="最大并行步骤数",
				type="integer",
				description="一次最多启动多少个就绪步骤，设为 1 时串行执行。",
				label_en="Maximum parallel steps",
				default=DEFAULT_PARALLEL_STEPS,
			),
		],
	)

	def __init__(self, mode: str = "por_first") -> None:
		self.mode = mode
		self.max_parallel_steps = DEFAULT_PARALLEL_STEPS

	def initialize(self, config: dict, plugin_ctx: PluginContext) -> None:
		super().initialize(config, plugin_ctx)
		self.mode = config.get("mode", "por_first")
		limit = config.get("max_parallel_steps", DEFAULT_PARALLEL_STEPS)
		if type(limit) is not int or limit < 1:
			raise ValueError("por.max_parallel_steps must be a positive integer")
		self.max_parallel_steps = limit

	def inspection_settings(self) -> dict:
		return {"mode": self.mode, "max_parallel_steps": self.max_parallel_steps}

	def create_loop(self, runtime: StrategyRuntime) -> PORLoop:
		return PORLoop(runtime, self.mode, self.max_parallel_steps)

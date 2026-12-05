"""Official ReAct strategy. 官方 ReAct 执行策略。"""

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from pathlib import Path

from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.errors import ExecutionTimeoutError, LLMError, MaxRoundsError
from axc_agent_engine.extensions.events import Event, EventType
from axc_agent_engine.extensions.runtime_services import MODEL_TURN
from axc_agent_engine.extensions.strategy import ExecutionStrategyPlugin, ReActTurnResult, StrategyRuntime
from axc_agent_engine.kernel import load_manifest
from axc_agent_engine.plugin_support.streams import managed_stream

Handoff = Callable[[dict, str], AsyncIterator[Event] | None]


class ReActLoop:
	def __init__(self, runtime: StrategyRuntime, handoff: Handoff | None = None) -> None:
		self.runtime = runtime
		self.handoff = handoff

	async def run(self, message: str, state: dict | None) -> AsyncGenerator[Event, None]:
		if state is not None:
			raise ValueError("ReAct requires a round checkpoint")
		runtime = self.runtime
		while True:
			try:
				runtime.begin_round()
			except (MaxRoundsError, ExecutionTimeoutError) as exc:
				yield Event.error(str(exc))
				return
			await runtime.checkpoint_round()
			if (reason := runtime.stop_reason()) is not None:
				yield Event.done(reason)
				return
			result: ReActTurnResult
			async with managed_stream(runtime.model_turn(message)) as turn:
				try:
					async for item in turn:
						if isinstance(item, ReActTurnResult):
							result = item
						else:
							yield item
				except (LLMError, RuntimeError) as exc:
					if (task := asyncio.current_task()) is not None and task.cancelling():
						raise  # Preserve failures raised during cancellation cleanup. 保留取消清理期间抛出的错误。
					await runtime.report_error(exc)
					yield Event.error(str(exc))
					return
			if result.result_submitted:
				yield Event.done("Result submitted for independent acceptance")
				return
			message = result.user_message or message
			next_loop = self.handoff(result.message, message) if self.handoff else None
			if next_loop is not None:
				async with managed_stream(next_loop) as events:
					async for event in events:
						yield event
				return
			if not result.has_tool_calls:
				yield Event(type=EventType.STREAM_END, content=result.content)
			await runtime.end_round(message, result.content, result.parsed_calls)
			for event in runtime.drain_events():
				yield event
			if not result.has_tool_calls:
				yield Event.done(result.content)
				return
			await self._checkpoint_tools(result)
			if (reason := runtime.stop_reason()) is not None:
				yield Event.done(reason)
				return

	async def _checkpoint_tools(self, result: ReActTurnResult) -> None:
		await self.runtime.checkpoint_round(
			[call.get("name", "") for call in result.parsed_calls],
			state={"phase": "react"} if self.handoff else None,
		)


class ReActPlugin(ExecutionStrategyPlugin):
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	services = (MODEL_TURN,)
	tool_declarations = ()
	capability_declarations = ()
	config_schema = config_schema(manifest.id, manifest.name, manifest.description, [])

	def create_loop(self, runtime: StrategyRuntime) -> ReActLoop:
		return ReActLoop(runtime)

"""CodeAct and PTC execution loops. CodeAct 与 PTC 执行循环。"""

import uuid
from collections.abc import AsyncGenerator

from axc_agent_engine.extensions.errors import ExecutionTimeoutError, MaxRoundsError
from axc_agent_engine.extensions.events import Event
from axc_agent_engine.extensions.execution_hooks import current_execution_hooks
from axc_agent_engine.extensions.programs import ProgramExecutor
from axc_agent_engine.extensions.strategy import ModelReply, StrategyRuntime
from axc_agent_engine.plugin_support.streams import managed_stream
from axc_agent_engine.plugin_support.tool_calls import parse_tool_calls
from axc_agent_engine.plugin_support.tool_events import tool_result_event

from .execution import ProgramExecution


class ProgramLoop:
	def __init__(self, runtime: StrategyRuntime, executor: ProgramExecutor, mode: str, settings: dict) -> None:
		self.runtime = runtime
		self.program = ProgramExecution(runtime, executor, mode, settings)

	async def run(self, message: str, state: dict | None) -> AsyncGenerator[Event, None]:
		if state is not None:
			raise ValueError("Program strategies resume only at completed round boundaries")
		runtime = self.runtime
		original = runtime.tools
		runtime.tools = original.for_run([self.program.definition()])
		try:
			async with managed_stream(self._rounds(message)) as events:
				async for event in events:
					yield event
		finally:
			runtime.tools.close()
			runtime.tools = original

	async def _rounds(self, message: str) -> AsyncGenerator[Event, None]:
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
			schemas = self.program.schemas()
			async with managed_stream(runtime.call_model(message, schemas)) as stream:
				async for item in stream:
					if isinstance(item, ModelReply):
						reply = item.message
					else:
						yield item
			for call in reply.get("tool_calls", []):
				if not call.get("id"):
					call["id"] = uuid.uuid4().hex
			runtime.append_message(reply)
			calls = parse_tool_calls(reply.get("tool_calls", []))
			if not calls:
				await runtime.end_round(message, reply.get("content", ""), [])
				yield Event.done(reply.get("content", ""))
				return
			async with managed_stream(self._tools(calls, schemas, message, reply.get("content", ""))) as events:
				async for event in events:
					yield event

	async def _tools(
		self, calls: list[dict], schemas: list[dict], message: str, content: str
	) -> AsyncGenerator[Event, None]:
		runtime = self.runtime
		visible = {schema["function"]["name"] for schema in schemas}
		for call in calls:
			if call["name"] not in visible:
				raise ValueError(f"Tool {call['name']} is not exposed by this strategy")
			call["name"] = runtime.tools.resolve_name(call["name"])
			call["explanation"] = content
			yield Event.tool_call(call["name"], call["id"], call["arguments"])
		results = await runtime.execute_tools(calls)
		runtime.append_tool_results(results)
		await runtime.end_round(message, content, calls)
		# Commit the complete round before exposing results. 交付结果前提交完整轮次，避免恢复遗漏同轮调用。
		await runtime.checkpoint_round([result.tool_name for result in results])
		for event in runtime.drain_events():
			yield event
		for result in results:
			yield tool_result_event(result)
		failures = [
			r.error
			for r in results
			if not r.success and (definition := runtime.tools.get(r.tool_name)) is not None and definition.ends_run
		]
		if await current_execution_hooks().result_submitted(failures[-1] if failures else ""):
			yield Event.done("Result submitted for independent acceptance")

"""Govern every program tool call using the active run. 在当前运行内管理每次程序工具调用。"""

import json
import uuid

from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.events import Event
from axc_agent_engine.extensions.execution_hooks import current_execution_hooks
from axc_agent_engine.extensions.programs import ProgramExecutor, ProgramRequest
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.strategy import StrategyRuntime
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugin_support.tool_events import tool_result_event

from .declarations import PROGRAM_DESCRIPTION


class ProgramExecution:
	def __init__(self, runtime: StrategyRuntime, executor: ProgramExecutor, mode: str, settings: dict) -> None:
		self.runtime, self.executor, self.mode, self.settings = runtime, executor, mode, settings
		self.name = "run_code" if mode == "ptc" else "execute_code"
		self.allowed: set[str] = set()
		self.calls = 0
		self.records: dict[str, dict] = {}

	def definition(self) -> ToolDefinition:
		declaration = ToolDeclaration(
			self.name,
			"程序执行",
			"Program execution",
			description=PROGRAM_DESCRIPTION,
			parameters={
				"type": "object",
				"properties": {"code": {"type": "string", "minLength": 1}},
				"required": ["code"],
			},
			capability="python_exec",
			risk_level="dangerous",
			invocation="agent",
			availability=None,
		)
		return ToolDefinition.from_declaration(
			declaration,
			ToolExecution(
				execute=self.execute,
				timeout=self.settings["program_timeout"],
				orchestrates_tools=True,
			),
		)

	def schemas(self) -> list[dict]:
		tools = self.runtime.tools.get_all()
		if self.mode == "ptc" and any(tool.deferred for tool in tools):
			raise ValueError("PTC requires explicitly loaded tools; deferred native schemas are unsupported")
		self.allowed = {t.name for t in tools if t.name != self.name and not t.ends_run and not t.deferred}
		if self.mode == "codeact":
			return self.runtime.tool_schemas()
		catalog = [t.to_openai_schema()["function"] for t in tools if t.name in self.allowed]
		program = self.runtime.tools.get(self.name)
		assert program is not None
		schema = program.to_openai_schema()
		schema["function"]["description"] += (
			" 使用 tools.call(name, **arguments) 或 tools.batch([{name, arguments, explanation?}, ...])。 "
			"结果含 success/content/error/artifacts，使用 content 前检查 success。 "
			"工具 SDK: " + json.dumps(catalog, ensure_ascii=False)
		)
		schema["function"]["name"] = self.runtime.tools.model_name(self.name)
		terminal = {self.runtime.tools.model_name(t.name) for t in tools if t.ends_run}
		return [schema, *[s for s in self.runtime.tool_schemas() if s["function"]["name"] in terminal]]

	async def execute(self, args: dict, context: dict) -> ToolOutput:
		self.calls, self.records = 0, {}
		request = ProgramRequest(
			args["code"],
			self.runtime.context.config.workspace,
			self.settings["program_timeout"],
			self.settings["max_output_bytes"],
		)
		executor = current_execution_hooks().program_executor(self.executor)
		result = await executor.run(request, self.dispatch)
		return ToolOutput(
			content={"stdout": result.stdout, "stderr": result.stderr, "exit_code": result.exit_code},
			content_type="json",
			is_error=result.exit_code != 0,
			context_records=self.records,
		)

	async def dispatch(self, calls: list[dict]) -> list[dict]:
		if self.mode != "ptc":
			raise ValueError("CodeAct programs do not expose tool RPC; call native tools directly")
		self.runtime.check_cancelled()
		if self.calls + len(calls) > self.settings["max_tool_calls"]:
			raise ValueError("Program exceeded max_tool_calls")
		normalized = [self._call(call) for call in calls]
		self.calls += len(calls)
		for call in normalized:
			self._emit(Event.tool_call(call["name"], call["id"], call["arguments"]))
		results = await self.runtime.execute_tools(normalized)
		for result in results:
			if result.output is not None:
				self.records.update(result.output.context_records)
			self._emit(tool_result_event(result))
		return [
			{
				"success": r.success,
				"content": r.output.content if r.output else None,
				"error": r.error,
				"artifacts": [a.to_dict() for a in r.output.artifacts] if r.output else [],
			}
			for r in results
		]

	def _call(self, call: dict) -> dict:
		if not isinstance(call, dict) or set(call) not in (
			{"name", "arguments"},
			{"name", "arguments", "explanation"},
		):
			raise ValueError("Program tool calls require name and arguments with optional explanation")
		if call["name"] not in self.allowed or not isinstance(call["arguments"], dict):
			raise ValueError("Program requested an unavailable tool or invalid arguments")
		if "explanation" in call and not isinstance(call["explanation"], str):
			raise ValueError("Program tool explanation must be a string")
		return {**call, "id": uuid.uuid4().hex}

	def _emit(self, event: Event) -> None:
		sink = self.runtime.context.runtime.event_sink
		if sink is not None:
			sink(event)
		else:
			self.runtime.context.runtime.pending_events.append(event)

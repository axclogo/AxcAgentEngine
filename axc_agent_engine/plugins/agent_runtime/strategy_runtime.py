"""Bound strategy operations supplied by the agent runtime. Agent 运行插件提供的策略操作实现。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass

from axc_agent_engine.extensions.agent_ports import HookManagerPort, ModelStreamPort
from axc_agent_engine.extensions.checkpoint import CheckpointStatus
from axc_agent_engine.extensions.errors import ExecutionTimeoutError, MaxRoundsError
from axc_agent_engine.extensions.events import Event
from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.runtime_ports import MessageStorePort, ModelCallerPort, ToolRegistryPort
from axc_agent_engine.extensions.runtime_services import MODEL_TURN, TOOL_EXECUTOR
from axc_agent_engine.extensions.strategy import ModelReply, ReActTurnResult
from axc_agent_engine.extensions.tool_result import ToolResult
from axc_agent_engine.plugin_support.context_budget import estimate_tokens


@dataclass
class BoundStrategyRuntime:
	"""Public operations bound to one run. 每次运行独享的策略接口。"""

	model_caller: ModelCallerPort
	tools: ToolRegistryPort
	hooks: HookManagerPort
	context: ExecutionContext
	messages: MessageStorePort
	stream: ModelStreamPort
	checkpoint: Callable[[str, CheckpointStatus, dict | None], Awaitable[None]]
	started_at: float = 0

	def check_cancelled(self) -> None:
		self.context.check_cancelled()

	def begin_round(self) -> int:
		self.check_cancelled()
		if self.context.state.current_round >= self.context.config.max_rounds:
			raise MaxRoundsError(f"Exceeded max rounds {self.context.config.max_rounds}")
		timeout = self.context.config.total_timeout
		if timeout and asyncio.get_running_loop().time() - self.started_at >= timeout:
			raise ExecutionTimeoutError(f"总执行超时（{timeout}s）")
		self.context.state.current_round += 1
		return self.context.state.current_round

	def model_turn(self, user_message: str) -> AsyncIterator[Event | ReActTurnResult]:
		"""Run one model and tool round with host hooks. 通过宿主钩子完成一次模型及工具调用。"""
		return self.context.services.require(MODEL_TURN)(self, user_message)

	def stop_reason(self) -> str | None:
		(stop, reason) = self.hooks.check_should_stop(self.context)
		return reason if stop else None

	async def report_error(self, error: Exception) -> None:
		await self.hooks.on_error(self.context, error)

	async def checkpoint_round(self, tools: list[str] | None = None, *, state: dict | None = None) -> None:
		if tools is None:
			await self.checkpoint("round", CheckpointStatus.RUNNING, {"phase": "round_start"})
		else:
			await self.checkpoint(
				"round",
				CheckpointStatus.COMPLETED,
				{"phase": "round_end", "tool_calls": tools, "forkable": True, "strategy_state": state},
			)

	def history(self) -> list[dict]:
		return self.messages.get_all()

	def append_message(self, message: dict) -> None:
		self.messages.append(message)

	async def call_model(
		self, user_message: str, tools: list[dict] | None = None
	) -> AsyncGenerator[Event | ModelReply, None]:
		"""Apply message hooks and stream the final reply. 应用消息钩子并产出模型事件和完整回复。"""
		self.check_cancelled()
		pending = await self.receive_messages()
		self.context.runtime.tool_schema_tokens = estimate_tokens(tools) if tools else 0
		messages = await self.hooks.transform_messages(
			self.history(), self.context, "\n".join(pending) if pending else user_message
		)
		async with aclosing(self.stream.call(messages, tools)) as response:
			async for item in response:
				if isinstance(item, Event):
					yield item
				else:
					(reply, events) = item
					for event in events:
						yield event
					yield ModelReply(reply)

	async def receive_messages(self) -> list[str]:
		"""Admit queued input into run history in order. 按顺序将补充消息写入运行历史。"""
		return await self.context.runtime.inbox.take() if self.context.runtime.inbox else []

	def tool_schemas(self) -> list[dict]:
		return self.tools.get_openai_schemas()

	async def execute_tools(self, calls: list[dict]) -> list[ToolResult]:
		"""Execute normalized calls under the agent's tool policy. 按 Agent 的工具策略执行标准化调用。"""
		return await self.context.services.require(TOOL_EXECUTOR)(calls, self.tools, self.hooks, self.context)

	def append_tool_results(self, results: list[ToolResult]) -> None:
		self.messages.append_tool_results(results)

	def drain_events(self) -> list[Event]:
		"""Deliver plugin events before starting another model round. 在下一次模型调用前交付插件事件。"""
		events = list(self.context.runtime.pending_events)
		self.context.runtime.pending_events.clear()
		return events

	async def end_round(self, user_message: str, reply: str, calls: list[dict]) -> None:
		await self.hooks.on_round_end(self.context, user_message, reply, calls)

	async def save_state(self, kind: str, state: dict, *, forkable: bool = False) -> None:
		await self.checkpoint(
			kind, CheckpointStatus.RUNNING, {"phase": "strategy_saved", "strategy_state": state, "forkable": forkable}
		)

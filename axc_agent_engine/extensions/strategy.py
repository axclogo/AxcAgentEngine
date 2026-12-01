"""Public strategy data and ports without concrete loops. 不依赖具体循环的公共策略数据与端口。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.checkpoint import CheckpointStatus
from axc_agent_engine.extensions.events import Event
from axc_agent_engine.extensions.execution import ExecutionContext, ExecutionState
from axc_agent_engine.extensions.tool_result import ToolResult

if TYPE_CHECKING:
	from axc_agent_engine.extensions.agent_ports import HookManagerPort, ModelStreamPort
	from axc_agent_engine.extensions.runtime_ports import MessageStorePort, ModelCallerPort, ToolRegistryPort


@dataclass(frozen=True)
class ModelReply:
	"""Final assistant message after streaming events. 流式事件之后的完整助手消息。"""

	message: dict


@dataclass
class ReActTurnResult:
	message: dict
	content: str
	parsed_calls: list[dict] = field(default_factory=list)
	has_tool_calls: bool = False
	result_submitted: bool = False
	failed: bool = False
	user_message: str = ""


class StrategyRuntime(Protocol):
	"""Public operations bound to one run. 每次运行独享的策略接口。"""

	model_caller: ModelCallerPort
	tools: ToolRegistryPort
	hooks: HookManagerPort
	context: ExecutionContext
	messages: MessageStorePort
	stream: ModelStreamPort

	@property
	def checkpoint(self) -> Callable[[str, CheckpointStatus, dict | None], Awaitable[None]]: ...

	started_at: float = 0

	def check_cancelled(self) -> None: ...

	def begin_round(self) -> int: ...

	def model_turn(self, user_message: str) -> AsyncIterator[Event | ReActTurnResult]: ...

	def stop_reason(self) -> str | None: ...

	async def report_error(self, error: Exception) -> None: ...

	async def checkpoint_round(self, tools: list[str] | None = None, *, state: dict | None = None) -> None: ...

	def history(self) -> list[dict]: ...

	def append_message(self, message: dict) -> None: ...

	def call_model(
		self, user_message: str, tools: list[dict] | None = None
	) -> AsyncGenerator[Event | ModelReply, None]: ...

	async def receive_messages(self) -> list[str]: ...

	def tool_schemas(self) -> list[dict]: ...

	async def execute_tools(self, calls: list[dict]) -> list[ToolResult]: ...

	def append_tool_results(self, results: list[ToolResult]) -> None: ...

	def drain_events(self) -> list[Event]: ...

	async def end_round(self, user_message: str, reply: str, calls: list[dict]) -> None: ...

	async def save_state(self, kind: str, state: dict, *, forkable: bool = False) -> None: ...


class ExecutionLoop(Protocol):
	"""Yield events through one terminal event. 每次运行产生事件，直到首个终止事件。"""

	def run(self, message: str, state: dict | None) -> AsyncGenerator[Event, None]: ...


class ExecutionStrategyPlugin(BasePlugin, ABC):
	"""Create a separate loop for each request. 为每次请求创建独立循环。"""

	state_version: int = 1
	defer_resume_input: bool = False

	def __init_subclass__(cls) -> None:
		super().__init_subclass__()
		validate_state_version(cls.state_version)

	def restore_state(self, snapshot: dict) -> dict | None:
		"""Validate and detach a saved continuation. 校验并复制已保存的续跑状态。"""
		owner = snapshot.get("strategy")
		if owner is None:
			raise ValueError(f"Cannot restore an unnamed checkpoint with strategy {self.name}")
		if owner != self.name:
			raise ValueError(f"Checkpoint requires strategy {owner}, configured {self.name}")
		version = snapshot.get("state_version")
		version = validate_state_version(version)
		state = deepcopy(snapshot.get("strategy_state"))
		if state is not None and (not isinstance(state, dict)):
			raise ValueError("strategy_state must be a dict or None")
		if version != self.state_version:
			state = self.migrate_state(state, version)
			if state is not None and (not isinstance(state, dict)):
				raise ValueError("migrate_state must return a dict or None")
		return state

	def migrate_state(self, state: dict | None, from_version: int) -> dict | None:
		"""Migrate an older snapshot before any run hooks. 在执行钩子前迁移旧版本的快照。"""
		raise ValueError(f"Strategy {self.name} cannot restore state version {from_version} as {self.state_version}")

	def inspection_settings(self) -> dict:
		"""Public settings suitable for inspection. 可供诊断展示的公开配置。"""
		return {}

	@abstractmethod
	def create_loop(self, runtime: StrategyRuntime) -> ExecutionLoop: ...


def validate_state_version(version: object) -> int:
	if type(version) is not int or version < 1:
		raise ValueError("Strategy state_version must be a positive integer")
	return version


class StepLoop(Protocol):
	def run_step(
		self,
		max_rounds: int,
		step_timeout: float = 0,
		emit_tool_events: bool = False,
		event_filter: Callable[[Event], bool] | None = None,
		round_budget: ExecutionState | None = None,
	) -> AsyncIterator[Event | ReActTurnResult]: ...

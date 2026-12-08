"""Structural Agent execution ports. Agent 执行组件的结构化公共端口。"""

from __future__ import annotations

from asyncio import Queue
from collections.abc import AsyncGenerator, AsyncIterator
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from axc_agent_engine.extensions.agent_description import AgentDescription, ToolCatalog
from axc_agent_engine.extensions.base import BasePlugin, PreToolCallDecision
from axc_agent_engine.extensions.checkpoint import ForkCleanupResult, ForkedRun
from axc_agent_engine.extensions.compaction import CompactionState
from axc_agent_engine.extensions.config_validation import AgentConfigIssue
from axc_agent_engine.extensions.events import Event
from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.resources import ResourceRegistry
from axc_agent_engine.extensions.run_request import RunCancellation, RunOptions, SendMessageStatus
from axc_agent_engine.extensions.schema import AgentConfig, LLMMessage
from axc_agent_engine.extensions.session import RewindResult, Session
from axc_agent_engine.extensions.tool_call import ToolCallOptions, ToolCallResult
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.kernel import Scope

if TYPE_CHECKING:
	from axc_agent_engine.extensions.runtime_ports import MessageStorePort


class Agent(Protocol):
	name: str
	description: str

	@property
	def strategy_name(self) -> str: ...

	@property
	def registered_name(self) -> str: ...

	@property
	def tools(self) -> ToolCatalog: ...

	def inspect(self) -> AgentDescription: ...

	async def call_tool(
		self, name: str, arguments: dict, *, options: ToolCallOptions | None = None
	) -> ToolCallResult: ...

	async def run(
		self, input: str | list[LLMMessage], *, session_id: str | None = None, options: RunOptions | None = None
	) -> str:
		"""Return final text; None uses no stored session. 返回最终文本；session_id=None 不读取或保存命名会话。"""
		...

	def stream_run(
		self, input: str | list[LLMMessage], *, session_id: str | None = None, options: RunOptions | None = None
	) -> AsyncIterator[Event]:
		"""Yield events; None uses no stored session. 迭代事件；session_id=None 每次独立，不自动生成会话 ID。"""
		...

	async def resume_run(self, run_id: str, input: str | None = None, *, options: RunOptions | None = None) -> str: ...

	def stream_resume_run(
		self, run_id: str, input: str | None = None, *, options: RunOptions | None = None
	) -> AsyncIterator[Event]: ...

	async def send_message(
		self, run_id: str, text: str, *, message_id: str, session_id: str | None = None
	) -> SendMessageStatus: ...

	async def fork_run(self, run_id: str, checkpoint_id: str, *, metadata: dict | None = None) -> ForkedRun: ...

	async def discard_fork(self, branch_run_id: str, *, branch_session_id: str) -> ForkCleanupResult: ...

	async def get_session(self, session_id: str) -> Session: ...

	async def find_session(self, session_id: str) -> Session | None: ...

	async def reset_session(self, session_id: str) -> None: ...

	async def clear_sessions(self) -> None: ...

	async def rewind_session(self, session_id: str, *, before_run_id: str) -> RewindResult: ...

	async def can_rewind(self, session_id: str, *, before_run_id: str) -> bool: ...

	async def get_compaction_state(self, session_id: str) -> CompactionState: ...

	async def find_compaction_state(self, session_id: str) -> CompactionState | None: ...

	async def compact_session(self, session_id: str) -> CompactionState: ...

	async def close(self) -> None: ...


class AgentLifecycle(Agent, Protocol):
	def _check_shutdown(self) -> None: ...

	def _stop_admission(self) -> None: ...


class ExecutorPort(Protocol):
	skip_user_init: bool

	@property
	def message_store(self) -> MessageStorePort: ...

	def mark_history_start(self, messages: list[dict]) -> None: ...

	def load_resume_snapshot(
		self, run_id: str, snapshot: dict, *, message: str = "", resume_metadata: dict | None = None
	) -> Event | None: ...

	def run_stream(self, user_message: str) -> AsyncGenerator[Event, None]: ...


class HookManagerPort(Protocol):
	@property
	def plugins(self) -> list[BasePlugin]: ...

	def fork_checkpoint_fields(self, ctx: ExecutionContext) -> dict: ...

	def fork_scopes(self, scopes: dict, source: dict, target: dict, states: dict | None) -> dict: ...

	def validate_scopes(self, scopes: dict) -> None: ...

	async def restore_session(self, ctx: ExecutionContext, states: dict) -> None: ...

	async def on_execution_start(self, ctx: ExecutionContext) -> None: ...

	async def on_execution_end(self, ctx: ExecutionContext, result: str, error: str) -> None: ...

	async def on_execution_complete(self, ctx: ExecutionContext, result: str, trace: dict) -> str: ...

	async def on_round_end(
		self, ctx: ExecutionContext, user_message: str, assistant_message: str, tool_calls: list
	) -> None: ...

	async def on_error(self, ctx: ExecutionContext, error: Exception) -> None: ...

	async def on_plan_created(self, ctx: ExecutionContext, plan_info: dict) -> None: ...

	async def on_step_completed(self, ctx: ExecutionContext, step_info: dict) -> None: ...

	async def post_llm_call(
		self, ctx: ExecutionContext, messages: list[dict], response: dict, duration_ms: int
	) -> None: ...

	async def apply_pre_tool_call(
		self, ctx: ExecutionContext, tool_name: str, arguments: dict
	) -> PreToolCallDecision: ...

	async def apply_post_tool_call(
		self, ctx: ExecutionContext, tool_name: str, arguments: dict, output: ToolOutput, duration_ms: int
	) -> ToolOutput: ...

	async def on_tool_call_failed(
		self, ctx: ExecutionContext, tool_name: str, arguments: dict, error: dict, duration_ms: int
	) -> None: ...

	def collect_context(self, ctx: ExecutionContext) -> str: ...

	async def transform_messages(
		self, messages: list[dict], ctx: ExecutionContext, current_message: str
	) -> list[dict]: ...

	def check_should_stop(self, ctx: ExecutionContext) -> tuple[bool, str]: ...

	def apply_pre_llm_call(
		self, ctx: ExecutionContext, messages: list[dict], tools: list[dict] | None
	) -> tuple[list[dict], list[dict] | None]: ...


class Host(Protocol):
	events: Queue[Event]

	def validate_agent_config(self, config: dict[str, Any]) -> list[AgentConfigIssue]: ...

	def load_agent_template(self, yaml_path: str | Path) -> AgentTemplate: ...

	def get_agent(self, name: str) -> Agent: ...

	def find_agent(self, name: str) -> Agent | None: ...

	def list_agents(self) -> list[Agent]: ...

	async def delete_session(self, name: str, session_id: str) -> None: ...

	async def call_tool(
		self,
		plugin: str,
		name: str,
		arguments: dict,
		*,
		config: dict,
		workspace: str,
		options: ToolCallOptions | None = None,
	) -> ToolCallResult: ...

	def is_run_active(self, run_id: str) -> bool: ...

	def cancel_run(self, run_id: str, *, reason: str) -> RunCancellation: ...

	async def unload_agent(self, name: str) -> None: ...

	async def close(self) -> None: ...


class HostRuntime(Host, Protocol):
	"""Plugin composition access, separate from the host facade. 插件装配访问，与宿主门面分离。"""

	@property
	def capabilities(self) -> Scope: ...

	@property
	def resources(self) -> ResourceRegistry: ...


class AgentTemplate(Protocol):
	config: AgentConfig

	async def instantiate(
		self,
		*,
		models: AgentModels,
		mounts: dict[str, object] | None = None,
		metadata: dict[str, object] | None = None,
		overrides: dict[str, object] | None = None,
	) -> Agent: ...


class ModelStreamPort(Protocol):
	def call(
		self, messages: list[dict], tools: list[dict] | None, /
	) -> AsyncGenerator[Event | tuple[dict, list[Event]], None]: ...

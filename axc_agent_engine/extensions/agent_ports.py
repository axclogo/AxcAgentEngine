"""Structural Agent execution ports. Agent 执行组件的结构化公共端口。"""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator
from typing import TYPE_CHECKING, Protocol

from axc_agent_engine.extensions.base import BasePlugin, PreToolCallDecision
from axc_agent_engine.extensions.checkpoint import ForkCleanupResult, ForkedRun, ForkFailure
from axc_agent_engine.extensions.compaction import CompactionState
from axc_agent_engine.extensions.events import Event
from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.resources import ResourceRegistry
from axc_agent_engine.extensions.schema import AgentConfig
from axc_agent_engine.extensions.session import RewindResult, Session
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.kernel import Scope

if TYPE_CHECKING:
	from axc_agent_engine.extensions.runtime_ports import MessageStorePort, ToolRegistryPort


class AgentPort(Protocol):
	@property
	def strategy_name(self) -> str: ...

	name: str
	description: str

	@property
	def registered_name(self) -> str: ...

	def inspect(self) -> dict[str, object]: ...

	@property
	def registry(self) -> ToolRegistryPort: ...

	async def send_message(self, run_id: str, text: str, *, message_id: str, session_id: str) -> str: ...

	async def chat(
		self,
		message: str,
		session_id: str = "",
		llm_options: dict | None = None,
		run_options: dict | None = None,
		metadata: dict | None = None,
	) -> str: ...

	async def chat_with_messages(
		self,
		messages: list[dict],
		session_id: str = "",
		llm_options: dict | None = None,
		run_options: dict | None = None,
		metadata: dict | None = None,
	) -> str: ...

	def stream(
		self,
		message: str,
		session_id: str = "",
		llm_options: dict | None = None,
		run_options: dict | None = None,
		metadata: dict | None = None,
	) -> AsyncGenerator[Event, None]: ...

	def stream_with_messages(
		self,
		messages: list[dict],
		session_id: str = "",
		llm_options: dict | None = None,
		run_options: dict | None = None,
		metadata: dict | None = None,
	) -> AsyncGenerator[Event, None]: ...

	async def fork_run(self, run_id: str, checkpoint_id: str, *, metadata: dict | None = None) -> ForkedRun: ...

	async def discard_fork(self, failure: ForkFailure) -> ForkCleanupResult: ...

	async def resume(
		self,
		run_id: str,
		message: str = "",
		llm_options: dict | None = None,
		run_options: dict | None = None,
		metadata: dict | None = None,
	) -> str: ...

	def resume_stream(
		self,
		run_id: str,
		message: str = "",
		llm_options: dict | None = None,
		run_options: dict | None = None,
		metadata: dict | None = None,
	) -> AsyncIterator[Event]: ...

	async def call_host_operation(self, operation: str, session_id: str) -> object: ...

	async def get_session(self, session_id: str) -> Session | None: ...

	async def reset_session(self, session_id: str = "") -> None: ...

	async def rewind_session(self, session_id: str, *, before_run_id: str) -> RewindResult: ...

	async def can_rewind(self, session_id: str, before_run_id: str) -> bool: ...

	async def close(self) -> None: ...

	def check_shutdown(self) -> None: ...

	def stop_admission(self) -> None: ...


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


class AgentHostPort(Protocol):
	async def get_compaction_state(self, agent_name: str, session_id: str) -> CompactionState | None: ...

	async def compact_session(self, agent_name: str, session_id: str) -> CompactionState: ...

	@property
	def capabilities(self) -> Scope: ...

	@property
	def resources(self) -> ResourceRegistry: ...

	def load_agent_template(self, yaml_path: str) -> AgentTemplatePort: ...

	def get_agent(self, name: str) -> AgentPort | None: ...

	def list_agents(self) -> list[AgentPort]: ...

	def cancel_run(self, run_id: str, reason: str = "cancelled") -> bool: ...

	async def unload_agent(self, name: str) -> None: ...

	async def close(self) -> None: ...


class AgentTemplatePort(Protocol):
	config: AgentConfig

	def instantiate(
		self,
		*,
		models: AgentModels,
		mounts: dict[str, object] | ResourceRegistry | None = None,
		metadata: dict[str, object] | None = None,
		overrides: dict[str, object] | None = None,
	) -> AgentPort: ...

	async def instantiate_async(
		self,
		*,
		models: AgentModels,
		mounts: dict[str, object] | ResourceRegistry | None = None,
		metadata: dict[str, object] | None = None,
		overrides: dict[str, object] | None = None,
	) -> AgentPort: ...


class ModelStreamPort(Protocol):
	def call(
		self, messages: list[dict], tools: list[dict] | None, /
	) -> AsyncGenerator[Event | tuple[dict, list[Event]], None]: ...

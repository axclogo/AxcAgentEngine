"""Agent — 对话入口。 User-facing chat entry point that wraps execution, sessions, tools, and plugins."""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass, replace
from typing import Any, Literal
from uuid import uuid4

from axc_agent_engine.extensions.agent import AgentDefinition, AgentResources, AgentScheduling
from axc_agent_engine.extensions.agent_description import (
	AgentDescription,
	StrategyDescription,
	ToolCatalog,
	ToolDescription,
)
from axc_agent_engine.extensions.agent_ports import ExecutorPort
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.checkpoint import (
	Checkpoint,
	CheckpointStore,
	ForkCleanupResult,
	ForkedRun,
	ForkFailure,
	attach_fork_failure,
	fork_checkpoint,
)
from axc_agent_engine.extensions.compaction import CompactionState
from axc_agent_engine.extensions.context import agent_info_from_runtime, model_info_from_models
from axc_agent_engine.extensions.errors import (
	ExecutionCancelledError,
	HostActionRequiredError,
	InvalidArgumentError,
	MessageDeliveryCode,
	MessageDeliveryError,
	MissingServiceError,
	NotFoundError,
	PluginInitError,
	ProviderError,
	StateConflictError,
)
from axc_agent_engine.extensions.events import TERMINAL_EVENTS, Event, EventType
from axc_agent_engine.extensions.execution import ExecutionConfig, ExecutionContext, ExecutionServices
from axc_agent_engine.extensions.execution_hooks import current_execution_hooks
from axc_agent_engine.extensions.input import InputProviderResult
from axc_agent_engine.extensions.interaction import InteractionChannel
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.policy import CapabilityInspector
from axc_agent_engine.extensions.run_context import checkpoint_owner_conflict, dict_or_empty
from axc_agent_engine.extensions.run_request import (
	RunOptions,
	RunRequest,
	SendMessageStatus,
	require_identifier,
	require_text,
)
from axc_agent_engine.extensions.runtime_services import (
	AGENT_RUNTIME_SERVICES,
	EXECUTOR_FACTORY,
	MODEL_CALLER_FACTORY,
	MODEL_RUN,
	SESSION_FACTORY,
	TOOL_POLICY_FACTORY,
	TOOL_REGISTRY_FACTORY,
	WORKFLOW_FACTORY,
)
from axc_agent_engine.extensions.schema import LLMMessage
from axc_agent_engine.extensions.session import RewindResult, Session
from axc_agent_engine.extensions.tool_call import ToolCallOptions, ToolCallResult
from axc_agent_engine.extensions.workflow import (
	WorkflowResumePlan,
	WorkflowResumeRequest,
)
from axc_agent_engine.plugin_support.concurrency import ExecutionLimiter
from axc_agent_engine.plugin_support.messages import (
	extract_last_user_message,
	normalize_multimodal_messages,
	validate_history,
)
from axc_agent_engine.plugin_support.streams import managed_stream
from axc_agent_engine.plugins.runtime.agent_runtime.input import PassthroughInputProvider
from axc_agent_engine.plugins.runtime.agent_runtime.loader import adopt_plugins
from axc_agent_engine.plugins.runtime.agent_runtime.plugin_manager import PluginManager
from axc_agent_engine.plugins.runtime.agent_runtime.runtime.concurrency import SessionExecutionGate
from axc_agent_engine.plugins.runtime.agent_runtime.runtime.inbox import receipt
from axc_agent_engine.plugins.runtime.agent_runtime.runtime.lifecycle import RunStreams
from axc_agent_engine.plugins.runtime.agent_runtime.runtime.manual import ManualToolExecution, execute_manual_tool
from axc_agent_engine.plugins.runtime.agent_runtime.runtime.run_control import RunControlRegistry
from axc_agent_engine.plugins.runtime.agent_runtime.strategy_selection import select_strategy

logger = logging.getLogger(__name__)


async def _final_text(events: AsyncIterator[Event]) -> str:
	async with managed_stream(events):
		async for event in events:
			if event.type == EventType.DONE:
				return event.content
			if event.type == EventType.ERROR:
				raise ProviderError(event.content)
			if event.type == EventType.CANCELLED:
				raise ExecutionCancelledError(event.content)
	raise RuntimeError("Execution ended without a terminal event")


@dataclass(frozen=True)
class _ForkAttempt:
	"""Branch and source identities for one fork attempt. 单次分叉的分支与来源标识。"""

	branch: ForkedRun
	source_run_id: str
	source_checkpoint_id: str


def _fork_failure(
	attempt: _ForkAttempt,
	cause: BaseException,
	rollback_error: str,
	checkpoint_written: bool | None,
	session_written: bool | None,
) -> ForkFailure:
	"""Build structured cleanup context for a failed fork. 构建失败分叉的结构化清理信息。"""
	branch = attempt.branch
	return ForkFailure(
		branch_run_id=branch.run_id,
		branch_session_id=branch.session_id,
		source_run_id=attempt.source_run_id,
		source_checkpoint_id=attempt.source_checkpoint_id,
		cause=f"{type(cause).__name__}: {cause}",
		rollback_error=rollback_error,
		checkpoint_written=checkpoint_written,
		session_written=session_written,
		cleaned=not rollback_error,
	)


class Agent:
	"""Runtime Agent created by AgentTemplate.instantiate(). 由 AgentTemplate.instantiate() 创建的运行实例。"""

	def __init__(
		self,
		plugins: list[BasePlugin],
		*,
		definition: AgentDefinition,
		models: AgentModels,
		resources: AgentResources | None = None,
	) -> None:
		if resources is None or resources.scope is None:
			raise ValueError("Agent requires an explicitly assembled resource scope")
		self._scope = resources.scope
		self._release = resources.release
		scheduling = resources.scheduling if resources.scheduling is not None else AgentScheduling()
		self.name = definition.name
		self._registered_name = definition.name
		self.description = definition.description
		self._system_prompt = definition.system_prompt
		self._runtime = definition.runtime
		self._strategy, self._strategy_reason = select_strategy(plugins, definition.runtime.strategy)
		self._default_model = models.default
		self._fallback_model = models.fallback
		self._utility_model = models.utility
		self._bind_resources(resources, scheduling)
		release = self._registry.close if resources.registry is None else None
		self._plugin_manager = PluginManager(adopt_plugins(plugins, self._scope, release))
		self._metadata = dict_or_empty(definition.metadata, "metadata")
		self._streams = RunStreams()
		self._close_task: asyncio.Task | None = None
		queue_timeout = self._runtime.concurrency.queue_timeout
		self._engine_limiter = ExecutionLimiter() if scheduling.engine_limiter is None else scheduling.engine_limiter
		self._agent_limiter = ExecutionLimiter(
			self._runtime.concurrency.max_agent_concurrent_runs,
			queue_timeout,
			name=f"agent:{definition.name}",
		)
		self._session_gate = SessionExecutionGate(
			self._runtime.concurrency.max_session_concurrent_runs,
			queue_timeout,
		)
		for plugin in plugins:
			tools = plugin.get_tools()
			plugin.validate_tools(tools)
			self._registry.register_many(tools, plugin_name=plugin.name)
		self._registry.freeze()
		self._scope.before_close(self._streams.close)
		logger.info(f"Agent '{definition.name}' loaded: {len(plugins)} plugins, {self._registry.count} tools")

	def _bind_resources(self, resources: AgentResources, scheduling: AgentScheduling) -> None:
		self._services = ExecutionServices() if resources.services is None else resources.services
		for key in AGENT_RUNTIME_SERVICES:
			self._scope.require(key)
		self._session_manager = (
			self._scope.require(SESSION_FACTORY)(self.name)
			if resources.session_manager is None
			else resources.session_manager
		)
		self._registry = (
			self._scope.require(TOOL_REGISTRY_FACTORY)() if resources.registry is None else resources.registry
		)
		self._services = replace(self._services, capabilities=self._scope)
		if self._services.policy_evaluator is None:
			policy = self._scope.require(TOOL_POLICY_FACTORY)(frozenset(self._runtime.allowed_capabilities))
			self._services = replace(self._services, policy_evaluator=policy)
		if self._services.run_control is None:
			self._services = replace(self._services, run_control=RunControlRegistry())
		assert self._services.run_control is not None
		self._run_control = self._services.run_control
		self._input_provider = (
			PassthroughInputProvider() if resources.input_provider is None else resources.input_provider
		)
		self._workflow_runtime = (
			self._scope.require(WORKFLOW_FACTORY)()
			if scheduling.workflow_runtime is None
			else scheduling.workflow_runtime
		)

	@property
	def registered_name(self) -> str:
		"""Stable name used for routing and stored state. 路由与持久化状态使用的固定注册名。"""
		return self._registered_name

	@property
	def strategy_name(self) -> str:
		"""The selected execution strategy. 已选定的执行策略。"""
		return self._strategy.name

	def inspect(self) -> AgentDescription:
		"""Describe configuration without running a turn. 返回有类型的装配描述，不执行对话或修改状态。"""
		policy = self._services.policy_evaluator
		assert policy is not None
		return AgentDescription(
			name=self.name,
			strategy=StrategyDescription(
				self._strategy.name,
				self._strategy_reason,
				self._strategy.state_version,
				self._strategy.inspection_settings(),
			),
			plugins=tuple(plugin.name for plugin in self._plugin_manager.plugins),
			allowed_capabilities=tuple(self._runtime.allowed_capabilities),
			policy=type(policy).__name__,
			tools=self.tools.list_tools(),
		)

	@property
	def tools(self) -> ToolCatalog:
		"""Return a read-only tool snapshot; execute through call_tool. 返回工具只读快照；通过 call_tool 执行。"""
		policy = self._services.policy_evaluator
		assert policy is not None
		descriptions = []
		sources = {item["name"]: item["source"] for item in self._registry.registration_log()}
		for tool in self._registry.get_all():
			if tool.declaration is None:
				raise PluginInitError(f"Tool {tool.name} does not carry a complete declaration")
			descriptions.append(
				ToolDescription(
					declaration=tool.declaration,
					capability_allowed=policy.allows_capability(tool.capability)
					if isinstance(policy, CapabilityInspector)
					else None,
					deferred=tool.deferred,
					plugin_name=sources.get(tool.name, ""),
				)
			)
		return ToolCatalog(tuple(descriptions))

	async def call_tool(self, name: str, arguments: dict, *, options: ToolCallOptions | None = None) -> ToolCallResult:
		"""Invoke one tool as a human without running the model. 以人工身份调用一个工具，不运行模型。"""
		self._streams.require_open()
		require_identifier(name, "tool name")
		options = ToolCallOptions() if options is None else options
		if not isinstance(options, ToolCallOptions):
			raise InvalidArgumentError("options must be ToolCallOptions or None")
		name = self._registry.resolve_name(name)
		if options.run_id is None:
			options = replace(options, run_id=uuid4().hex)
		request = RunRequest.create(
			"",
			stream=False,
			options=RunOptions(run_id=options.run_id, interaction_channel=options.interaction_channel),
		)
		execution = ManualToolExecution(
			self._registry, self._plugin_manager, self._execution_context(request), options, self._run_control
		)
		return await self._streams.call(lambda: execute_manual_tool(name, arguments, execution))

	async def send_message(
		self, run_id: str, text: str, *, message_id: str, session_id: str | None = None
	) -> SendMessageStatus:
		"""Persist follow-up input or return its receipt. 持久化插话或返回回执；不存在、冲突及满队列明确抛错。"""
		require_text(text, "text")
		for name, value in (("run_id", run_id), ("message_id", message_id)):
			require_identifier(value, name)
		if session_id is not None:
			require_identifier(session_id, "session_id")
		session_id = session_id or ""
		control = self._services.run_control
		token = control.token(run_id) if control else None
		if token is not None:
			for ctx in token.contexts:
				if ctx.runtime.agent_owner is self and ctx.state.metadata.get("session_id", "") == session_id:
					return self._message_status(await ctx.runtime.inbox.send(message_id, text), run_id)
			raise MessageDeliveryError(
				MessageDeliveryCode.OWNERSHIP_MISMATCH,
				f"Run {run_id} belongs to another Agent or session {session_id}",
			)
		store = self._services.checkpoint_store
		checkpoint = await store.find_latest_checkpoint(run_id) if store is not None else None
		if checkpoint is None:
			raise NotFoundError(f"Run not found: {run_id}")
		meta = checkpoint.state.get("metadata", {})
		if meta.get("agent_name") != self.registered_name or meta.get("session_id", "") != session_id:
			raise MessageDeliveryError(
				MessageDeliveryCode.OWNERSHIP_MISMATCH,
				f"Run {run_id} belongs to another Agent or session {session_id}",
			)
		inbox = checkpoint.state.get("inbox", {})
		status = receipt(dict(inbox.get("entries", [])), inbox.get("consumed", 0), message_id, text, False)
		return self._message_status(status, run_id)

	@staticmethod
	def _message_status(status: str, run_id: str) -> SendMessageStatus:
		if status in {"closed", "full"}:
			raise MessageDeliveryError(MessageDeliveryCode(status), f"Run {run_id} inbox is {status}")
		return SendMessageStatus(status)

	async def run(
		self, input: str | list[LLMMessage], *, session_id: str | None = None, options: RunOptions | None = None
	) -> str:
		"""Return final text; None uses no stored session. 返回最终文本；session_id=None 不读取或保存命名会话。"""
		request = RunRequest.create(input, session_id=session_id, stream=False, options=options)
		return await _final_text(self._execute_stream(request))

	def stream_run(
		self, input: str | list[LLMMessage], *, session_id: str | None = None, options: RunOptions | None = None
	) -> AsyncGenerator[Event, None]:
		"""Yield events; None uses no stored session. 迭代事件；session_id=None 每次独立，不自动生成会话 ID。"""
		return self._execute_stream(RunRequest.create(input, session_id=session_id, options=options))

	async def fork_run(self, run_id: str, checkpoint_id: str, *, metadata: dict | None = None) -> ForkedRun:
		"""Create an independent run at an exact stored cut. 从指定切点分叉；缺失、归属冲突或未知效果明确抛错。"""
		require_identifier(run_id, "run_id")
		require_identifier(checkpoint_id, "checkpoint_id")
		store = self._services.checkpoint_store
		if store is None:
			raise MissingServiceError(f"Forking run {run_id} requires HostServices.checkpoint_store")
		checkpoint = next((cp for cp in await store.list_checkpoints(run_id) if cp.id == checkpoint_id), None)
		if checkpoint is None:
			raise NotFoundError(f"Checkpoint {checkpoint_id} not found in run {run_id}")
		state = checkpoint.state
		if not isinstance(state.get("system_prompt"), str):
			raise StateConflictError(f"Checkpoint {checkpoint_id} requires its recorded system_prompt")
		meta = state.get("metadata", {})
		caller = {**self._metadata, **dict_or_empty(metadata, "metadata")}
		if meta.get("agent_name") != self.registered_name:
			raise StateConflictError(f"Checkpoint {checkpoint_id} belongs to another Agent")
		if conflict := checkpoint_owner_conflict(state.get("owner", {}), caller, exact=True):
			raise StateConflictError(f"Checkpoint {checkpoint_id}: {conflict}")
		if reason := checkpoint.fork_blocker:
			raise StateConflictError(f"Checkpoint {checkpoint_id}: {reason}")
		validate_history(state["messages"])
		continuation = self._strategy.restore_state(state)
		branch = ForkedRun(uuid4().hex, uuid4().hex)
		attempt = _ForkAttempt(branch, run_id, checkpoint_id)
		source = {**caller, **meta}
		target = {**source, "session_id": branch.session_id, "run_id": branch.run_id}
		scopes = self._plugin_manager.fork_scopes(state.get("plugin_scopes", {}), source, target, state["fork_state"])
		seed = fork_checkpoint(checkpoint, branch, scopes, continuation, self._strategy.state_version)
		await self._persist_fork(store, seed, attempt)
		return branch

	async def _persist_fork(self, store: CheckpointStore, seed: Checkpoint, attempt: _ForkAttempt) -> None:
		branch = attempt.branch
		with self._run_control.claim(branch.run_id):
			if await store.find_latest_checkpoint(branch.run_id) is not None:
				raise StateConflictError(f"Branch run already exists: {branch.run_id}")
			checkpoint_saved = False
			try:
				await store.save_checkpoint(seed)
				checkpoint_saved = True
			finally:
				if not checkpoint_saved and (exc := sys.exception()):
					rollback_error = await self._rollback_fork(branch, store)
					attach_fork_failure(exc, _fork_failure(attempt, exc, rollback_error, None, False))
			session_saved = False
			try:
				await self._session_manager.replace_history(
					branch.session_id, self._session_history(seed.state["messages"], seed.state["system_prompt"])
				)
				session_saved = True
			finally:
				if not session_saved and (exc := sys.exception()):
					rollback_error = await self._rollback_fork(branch, store)
					attach_fork_failure(exc, _fork_failure(attempt, exc, rollback_error, True, None))

	async def _rollback_fork(self, branch: ForkedRun, store: CheckpointStore) -> str:
		"""Best-effort cleanup of a failed fork. 尽力清理失败的分叉。"""
		results = await asyncio.gather(
			store.delete_run(branch.run_id), self._session_manager.remove(branch.session_id), return_exceptions=True
		)
		errors = [
			f"{name}: {type(error).__name__}: {error}"
			for name, error in zip(("checkpoint", "session"), results)
			if isinstance(error, BaseException)
		]
		if errors:
			logger.error(
				"Fork rollback incomplete: branch_run_id=%s branch_session_id=%s errors=%s",
				branch.run_id,
				branch.session_id,
				"; ".join(errors),
			)
		return "; ".join(errors)

	async def discard_fork(self, branch_run_id: str, *, branch_session_id: str) -> ForkCleanupResult:
		"""Clean a failed fork after storage recovers. 存储恢复后清理失败的分叉。"""
		require_identifier(branch_run_id, "branch_run_id")
		require_identifier(branch_session_id, "branch_session_id")
		errors: list[str] = []
		store = self._services.checkpoint_store
		if store is None:
			raise MissingServiceError(f"Discarding branch {branch_run_id} requires HostServices.checkpoint_store")
		operations = {
			"session": self._session_manager.remove(branch_session_id),
			"checkpoint": store.delete_run(branch_run_id),
		}
		results = await asyncio.gather(*operations.values(), return_exceptions=True)
		removed = set()
		for name, result in zip(operations, results):
			if isinstance(result, BaseException) and not isinstance(result, Exception):
				raise result
			if isinstance(result, Exception):
				errors.append(f"{name}: {type(result).__name__}: {result}")
			else:
				removed.add(name)
		if errors:
			raise HostActionRequiredError(
				f"Cleanup failed for branch {branch_run_id}, session {branch_session_id}: {'; '.join(errors)}"
			)
		checkpoint_removed, session_removed = "checkpoint" in removed, "session" in removed
		return ForkCleanupResult(
			branch_run_id=branch_run_id,
			branch_session_id=branch_session_id,
			cleaned=checkpoint_removed and session_removed,
			checkpoint_removed=checkpoint_removed,
			session_removed=session_removed,
			errors=tuple(errors),
		)

	async def resume_run(self, run_id: str, input: str | None = None, *, options: RunOptions | None = None) -> str:
		"""Resume a saved run and return its final reply. 恢复已保存运行并返回回复；缺失检查点或状态冲突抛对应异常。"""
		return await _final_text(self.stream_resume_run(run_id, input, options=options))

	def stream_resume_run(
		self, run_id: str, input: str | None = None, *, options: RunOptions | None = None
	) -> AsyncIterator[Event]:
		"""Stream a resumed run with optional new input. 流式恢复运行，可传新输入；未知写入结果须宿主先核对。"""
		require_identifier(run_id, "run_id")
		if input is not None:
			require_text(input, "input")
		options = RunOptions() if options is None else options
		if not isinstance(options, RunOptions):
			raise InvalidArgumentError("options must be RunOptions or None")
		if options.run_id is not None and options.run_id != run_id:
			raise InvalidArgumentError(f"RunOptions.run_id conflicts with resume run {run_id}")
		if self._services.checkpoint_store is None:
			raise MissingServiceError(f"Resuming run {run_id} requires HostServices.checkpoint_store")
		request = WorkflowResumeRequest(
			run_id=run_id,
			message=input or "",
			handler=lambda plan: self._resume_from_workflow_plan(plan, input or "", options),
			checkpoint_store=self._services.checkpoint_store,
			metadata=options.metadata,
		)
		return self._claimed_stream(run_id, lambda: self._workflow_runtime.resume(request), options.interaction_channel)

	async def _resume_from_workflow_plan(
		self,
		plan: WorkflowResumePlan,
		message: str,
		options: RunOptions,
	) -> AsyncIterator[Event]:
		"""Restore the selected run and its session. 还原工作流选定的运行和会话。"""
		if plan.kind in {"handler", "missing"} and not plan.snapshot:
			raise NotFoundError(f"Checkpoint not found for run {plan.run_id}")
		owner = plan.snapshot.get("metadata", {}).get("agent_name")
		if owner and owner != self.registered_name:
			raise StateConflictError(f"Checkpoint {plan.run_id} belongs to Agent {owner}, not {self.registered_name}")
		run_id = plan.run_id
		session_id = plan.session_id
		async with self._slots(session_id):
			await self._check_resume_cut(plan)
			request = RunRequest.create(message, session_id=session_id or None, options=replace(options, run_id=run_id))
			ctx = self._execution_context(request)
			executor = self._create_executor(ctx)
			replay = executor.load_resume_snapshot(
				run_id, plan.snapshot, message=message, resume_metadata=options.metadata
			)
			ctx.state.metadata.update(request.metadata, agent_name=self.registered_name, session_id=session_id)
			if replay is not None:
				event = replay
			else:
				if (seed := plan.snapshot.get("session_seed")) is not None:
					await self._plugin_manager.restore_session(ctx, seed)
				async with aclosing(executor.run_stream(message)) as events:
					async for event in events:
						if event.type in TERMINAL_EVENTS:
							break
						yield event
				await self._save_session(session_id, executor, plan.snapshot["system_prompt"])
		yield event

	async def _check_resume_cut(self, plan: WorkflowResumePlan) -> None:
		store = self._services.checkpoint_store
		if store is not None and (snapshot_id := plan.metadata.get("checkpoint_id")):
			current = await store.find_latest_checkpoint(plan.run_id)
			if (
				current is None
				or current.id != snapshot_id
				or current.sequence != plan.snapshot.get("sequence", current.sequence)
			):
				raise StateConflictError(f"Checkpoint changed while waiting for run {plan.run_id}. Retry resume")

	async def _call_host_operation(self, operation: str, session_id: str) -> object:
		"""Run declared host operations under lifecycle ownership. 在生命周期管理下执行声明的宿主操作。"""
		return await self._streams.call(lambda: self._host_operation(operation, session_id))

	async def _host_operation(self, operation: str, session_id: str) -> object:
		require_identifier(session_id, "session_id")
		providers = [p for p in self._plugin_manager.plugins if operation in p.host_operations]
		if len(providers) != 1:
			raise MissingServiceError(f"Operation {operation} requires exactly one loaded compression plugin")
		provider = providers[0]
		ctx = ExecutionContext(services=self._services)
		ctx.state.metadata.update(agent_name=self.registered_name, session_id=session_id)
		with self._scope.require(MODEL_RUN)(ctx, self._plugin_manager):
			if operation in provider.exclusive_host_operations:
				async with self._session_gate.exclusive(session_id):
					return await provider.call_host_operation(operation, ctx)
			return await provider.call_host_operation(operation, ctx)

	async def get_session(self, session_id: str) -> Session:
		"""Return a session or raise NotFoundError. 返回会话；不存在时抛 NotFoundError，不修改历史。"""
		session = await self.find_session(session_id)
		if session is None:
			raise NotFoundError(f"Session {session_id} not found for Agent {self.registered_name}")
		return session

	async def find_session(self, session_id: str) -> Session | None:
		"""Find a session; absence is represented by None. 查询会话；不存在时返回 None。"""
		require_identifier(session_id, "session_id")
		return await self._session_manager.get(session_id)

	async def reset_session(self, session_id: str) -> None:
		"""Remove one existing session and notify plugins. 删除指定会话并通知插件；不存在时抛 NotFoundError。"""
		await self.get_session(session_id)
		await self._reset_sessions(session_id)

	async def clear_sessions(self) -> None:
		"""Remove all sessions owned by this Agent. 删除此 Agent 的全部会话并通知插件。"""
		await self._reset_sessions("")

	async def _reset_sessions(self, session_id: str) -> None:
		async with self._session_gate.reset(session_id):
			for plugin in self._plugin_manager.plugins:
				await plugin.on_session_reset(self.registered_name, session_id)
			if session_id:
				await self._session_manager.remove(session_id)
			else:
				await self._session_manager.clear()

	async def find_compaction_state(self, session_id: str) -> CompactionState | None:
		"""Query compression without modifying the session. 查询压缩状态，不修改会话；未压缩返回 None。"""
		result = await self._call_host_operation("get_compaction_state", session_id)
		if result is not None and not isinstance(result, CompactionState):
			raise StateConflictError(f"Compression provider returned invalid state for session {session_id}")
		return result

	async def get_compaction_state(self, session_id: str) -> CompactionState:
		"""Return the saved compression boundary or raise NotFoundError. 返回压缩边界；不存在时抛 NotFoundError。"""
		result = await self.find_compaction_state(session_id)
		if result is None:
			raise NotFoundError(f"Session {session_id} has no compression boundary")
		return result

	async def compact_session(self, session_id: str) -> CompactionState:
		"""Compress session context using the configured plugin. 用已配置插件压缩会话；缺失插件抛 MissingServiceError。"""
		result = await self._call_host_operation("compact_session", session_id)
		if not isinstance(result, CompactionState):
			raise StateConflictError(f"Compression produced no boundary for session {session_id}")
		return result

	async def rewind_session(self, session_id: str, *, before_run_id: str) -> RewindResult:
		"""Restore a session to the history loaded before one run. 将会话恢复到某次运行开始前的历史。"""
		if not isinstance(session_id, str) or not session_id.strip():
			raise InvalidArgumentError(f"session_id must be a nonempty string: {session_id!r}")
		if not isinstance(before_run_id, str) or not before_run_id.strip():
			raise InvalidArgumentError(f"before_run_id must be a nonempty string: {before_run_id!r}")
		checkpoint = await self._rewind_checkpoint(session_id, before_run_id)
		if checkpoint is None:
			raise NotFoundError(f"No rewind record for run {before_run_id} in session {session_id}")
		if not isinstance(checkpoint.state.get("system_prompt"), str):
			raise StateConflictError(f"Checkpoint {checkpoint.id} requires its recorded system_prompt")
		history = checkpoint.state["history_start"]
		validate_history(history)
		async with self._session_gate.reset(session_id):
			for plugin in self._plugin_manager.plugins:
				await plugin.on_session_rewind(self.registered_name, session_id, before_run_id)
			previous = await self._session_manager.replace_history(session_id, history)
		return RewindResult(max(0, previous - len(history)), len(history))

	async def can_rewind(self, session_id: str, *, before_run_id: str) -> bool:
		"""Report whether a run has a usable rewind record. 返回该运行是否有可用的回退记录。"""
		require_identifier(session_id, "session_id")
		require_identifier(before_run_id, "before_run_id")
		if self._services.checkpoint_store is None:
			raise MissingServiceError("Rewind requires HostServices.checkpoint_store")
		checkpoint = await self._rewind_checkpoint(session_id, before_run_id)
		if checkpoint is None or not isinstance(checkpoint.state.get("system_prompt"), str):
			return False
		try:
			validate_history(checkpoint.state["history_start"])
		except ValueError:
			return False
		return True

	async def _rewind_checkpoint(self, session_id: str, before_run_id: str) -> Checkpoint | None:
		"""Find the start record with its history and instruction source. 查找同时保留历史与指令来源的开始记录。"""
		store = self._services.checkpoint_store
		if store is None:
			raise MissingServiceError(f"Rewinding run {before_run_id} requires HostServices.checkpoint_store")
		for checkpoint in await store.list_checkpoints(before_run_id):
			state = checkpoint.state
			if state.get("phase") != "start":
				continue
			meta = state.get("metadata", {})
			if meta.get("session_id") != session_id or meta.get("agent_name") != self.registered_name:
				continue
			if isinstance(state.get("history_start"), list):
				return checkpoint
		return None

	@asynccontextmanager
	async def _slots(self, session_id: str) -> AsyncIterator[None]:
		async with self._engine_limiter.slot(), self._agent_limiter.slot(), self._session_gate.slot(session_id):
			yield

	async def close(self) -> None:
		self._stop_admission()
		if self._close_task is None or self._close_task.done() and self._close_task.exception() is not None:
			self._close_task = asyncio.create_task(self._close_resources())
		await asyncio.shield(self._close_task)

	def _check_shutdown(self) -> None:
		self._streams.check_shutdown()

	def _stop_admission(self) -> None:
		"""Reject new runs before shutdown starts awaiting resources. 关闭开始等待资源前拒绝新运行。"""
		self._streams.stop_admission()

	async def _close_resources(self) -> None:
		await self._scope.close()
		if self._release is not None:
			await self._release()

	def _execute_stream(self, request: RunRequest) -> AsyncGenerator[Event, None]:
		return self._claimed_stream(
			request.metadata["run_id"], lambda: self._execute_request(request), request.options.interaction_channel
		)

	def _claimed_stream(
		self, run_id: str, open_stream: Callable[[], AsyncIterator[Event]], channel: InteractionChannel | None = None
	) -> AsyncGenerator[Event, None]:
		self._streams.require_open()
		return self._streams.stream(lambda: self._owned_stream(run_id, open_stream, channel))

	async def _owned_stream(
		self, run_id: str, open_stream: Callable[[], AsyncIterator[Event]], channel: InteractionChannel | None = None
	) -> AsyncGenerator[Event, None]:
		if channel is not None:
			channel._bind_run(run_id)
		reason: Literal["run_finished", "run_cancelled"] = "run_finished"
		try:
			with self._run_control.claim(run_id):
				async with managed_stream(open_stream()) as events:
					async for event in events:
						if event.type in TERMINAL_EVENTS:
							if event.type == EventType.CANCELLED:
								reason = "run_cancelled"
							break
						yield event
					else:
						return
		finally:
			if channel is not None:
				if isinstance(sys.exception(), (asyncio.CancelledError, ExecutionCancelledError, GeneratorExit)):
					reason = "run_cancelled"
				channel._close_run(reason)
		yield event

	async def _execute_request(self, request: RunRequest) -> AsyncGenerator[Event, None]:
		async with self._slots(request.session_id):
			ctx = self._execution_context(request)
			executor = self._create_executor(ctx)
			executor.message_store.init_system_prompt(self._system_prompt)
			raw_messages = (
				request.messages
				if request.messages is not None
				else [{"role": "user", "content": request.user_message}]
			)
			processed = await self._process_input(raw_messages, request.session_id)
			if not processed.messages:
				raise InvalidArgumentError("Input provider produced no messages")
			processed.messages = normalize_multimodal_messages(processed.messages)
			effective_user_message = extract_last_user_message(processed.messages)
			if processed.artifacts:
				ctx.state.metadata["input_artifacts"] = processed.artifacts
			if processed.metadata:
				ctx.state.metadata["input_metadata"] = processed.metadata
			if request.session_id:
				session = await self._session_manager.get_or_create(request.session_id)
				self._session_manager.restore_context(session, executor.message_store)
				executor.mark_history_start(session.messages)
			executor.message_store.extend(processed.messages)
			executor.skip_user_init = True
			ctx.add_image_tokens(processed.messages)
			async with aclosing(executor.run_stream(effective_user_message)) as events:
				async for event in events:
					if event.type in TERMINAL_EVENTS:
						break
					yield event
			await self._save_session(request.session_id, executor, self._system_prompt)
		yield event

	async def _save_session(self, session_id: str, executor: ExecutorPort, system_prompt: str) -> None:
		if session_id:
			await self._session_manager.replace_history(
				session_id, self._session_history(executor.message_store.get_all(), system_prompt)
			)

	@staticmethod
	def _session_history(messages: list[dict], system_prompt: str) -> list[dict]:
		"""Host instructions belong to run configuration, not session history. 宿主指令属于运行配置，不属于会话历史。"""
		if system_prompt and messages and messages[0] == {"role": "system", "content": system_prompt}:
			return messages[1:]
		return messages

	def _execution_context(self, request: RunRequest) -> ExecutionContext:
		config = ExecutionConfig(
			system_prompt=self._system_prompt,
			max_rounds=self._runtime.max_rounds,
			stream=request.stream,
			thinking=self._runtime.thinking,
			parallel_tool_calls=self._runtime.parallel_tool_calls,
			max_parallel_tool_calls=self._runtime.max_parallel_tool_calls,
			human_in_the_loop=self._runtime.human_in_the_loop,
			stream_idle_timeout=request.options.stream_idle_timeout or self._runtime.stream_idle_timeout,
			workspace=self._runtime.workspace,
			step_timeout=self._runtime.step_timeout,
			total_timeout=self._runtime.total_timeout,
			allowed_capabilities=frozenset(self._runtime.allowed_capabilities),
		)
		services = replace(self._services)
		ctx = ExecutionContext(config=config, services=services, utility_model=self._utility_model)
		model_info = model_info_from_models(self._default_model, self._fallback_model, self._utility_model)
		strategy = self._strategy.name
		agent_info = agent_info_from_runtime(
			name=self.registered_name,
			description=self.description,
			workspace=self._runtime.workspace,
			session_id=request.session_id,
			strategy=strategy,
		)
		ctx.runtime.agent_owner = self
		ctx.runtime.model_info = model_info
		ctx.runtime.agent_info = agent_info
		ctx.state.metadata["model"] = model_info.to_dict()
		ctx.state.metadata["agent"] = agent_info.to_dict()
		if self._metadata:
			ctx.state.metadata.update(self._metadata)
		if request.metadata:
			ctx.state.metadata.update(request.metadata)
		current_execution_hooks().prepare_context(ctx)
		ctx.state.metadata["agent_name"] = self.registered_name
		ctx.state.metadata["session_id"] = request.session_id
		if request.llm_options:
			ctx.runtime.llm_options = dict(request.llm_options)
		ctx.runtime.interaction_channel = request.options.interaction_channel
		return ctx

	def _create_executor(self, ctx: ExecutionContext) -> ExecutorPort:
		pm = self._plugin_manager
		llm_caller = self._scope.require(MODEL_CALLER_FACTORY)(
			primary=self._default_model, fallback=self._fallback_model, plugin_manager=pm
		)
		return self._scope.require(EXECUTOR_FACTORY)(
			llm_caller=llm_caller,
			registry=self._registry,
			plugin_manager=pm,
			ctx=ctx,
			strategy=self._strategy,
		)

	async def _process_input(self, messages: list[dict[str, Any]], session_id: str) -> InputProviderResult:
		context = {
			"agent_name": self.registered_name,
			"session_id": session_id,
			"workspace": self._runtime.workspace,
		}
		return await self._input_provider.process(messages, context)

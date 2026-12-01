"""Agent — 对话入口。

English: User-facing chat entry point that wraps execution, sessions, tools, and plugins.
"""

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
from axc_agent_engine.extensions.context import agent_info_from_runtime, model_info_from_models
from axc_agent_engine.extensions.errors import CancelledError, ProviderError
from axc_agent_engine.extensions.events import TERMINAL_EVENTS, Event, EventType
from axc_agent_engine.extensions.execution import ExecutionConfig, ExecutionContext, ExecutionServices
from axc_agent_engine.extensions.execution_hooks import current_execution_hooks
from axc_agent_engine.extensions.input import InputProviderResult
from axc_agent_engine.extensions.interaction import InteractionChannel
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.policy import CapabilityInspector
from axc_agent_engine.extensions.run_context import checkpoint_owner_conflict, context_run_id, dict_or_empty
from axc_agent_engine.extensions.run_request import RunContext, RunOptions, RunRequest
from axc_agent_engine.extensions.runtime_ports import ToolRegistryPort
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
from axc_agent_engine.extensions.session import RewindResult, Session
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
from axc_agent_engine.plugins.agent_runtime.input import PassthroughInputProvider
from axc_agent_engine.plugins.agent_runtime.loader import adopt_plugins
from axc_agent_engine.plugins.agent_runtime.plugin_manager import PluginManager
from axc_agent_engine.plugins.agent_runtime.runtime.concurrency import SessionExecutionGate
from axc_agent_engine.plugins.agent_runtime.runtime.inbox import receipt
from axc_agent_engine.plugins.agent_runtime.runtime.lifecycle import RunStreams
from axc_agent_engine.plugins.agent_runtime.runtime.run_control import RunControlRegistry
from axc_agent_engine.plugins.agent_runtime.strategy_selection import select_strategy

logger = logging.getLogger(__name__)


async def _final_text(events: AsyncIterator[Event]) -> str:
	async with managed_stream(events):
		async for event in events:
			if event.type == EventType.DONE:
				return event.content
			if event.type == EventType.ERROR:
				raise ProviderError(event.content)
			if event.type == EventType.CANCELLED:
				raise CancelledError(event.content)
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
	"""Agent 实例 — 由 AgentTemplate.instantiate() 创建。

	English: Runtime Agent instance created by AgentTemplate.instantiate().
	"""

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
			self._registry.register_many(tools)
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

	def inspect(self) -> dict[str, Any]:
		"""Describe the actual agent without executing a turn. 查看 Agent 的有效装配与当前工具。"""
		policy = self._services.policy_evaluator
		assert policy is not None
		return {
			"agent": self.name,
			"strategy": {
				"name": self._strategy.name,
				"reason": self._strategy_reason,
				"state_version": self._strategy.state_version,
				"settings": self._strategy.inspection_settings(),
			},
			"plugins": [plugin.name for plugin in self._plugin_manager.plugins],
			"allowed_capabilities": list(self._runtime.allowed_capabilities),
			"policy": type(policy).__name__,
			"tools": [
				{
					"name": tool.name,
					"capability": tool.capability,
					"capability_allowed": policy.allows_capability(tool.capability)
					if isinstance(policy, CapabilityInspector)
					else None,
					"risk_level": tool.risk_level,
					"deferred": tool.deferred,
				}
				for tool in self._registry.get_all()
			],
		}

	@property
	def registry(self) -> ToolRegistryPort:
		return self._registry

	async def send_message(self, run_id: str, text: str, *, message_id: str, session_id: str) -> str:
		"""Submit user input to an active run. 将用户输入交给指定会话的活动运行。"""
		control = self._services.run_control
		token = control.token(run_id) if control else None
		if token is not None:
			for ctx in token.contexts:
				if ctx.runtime.agent_owner is self and ctx.state.metadata.get("session_id", "") == session_id:
					return await ctx.runtime.inbox.send(message_id, text)
			return "closed"
		store = self._services.checkpoint_store
		checkpoint = await store.latest(run_id) if store else None
		if checkpoint:
			meta = checkpoint.state.get("metadata", {})
			if meta.get("agent_name") == self.registered_name and meta.get("session_id", "") == session_id:
				inbox = checkpoint.state.get("inbox", {})
				return receipt(dict(inbox.get("entries", [])), inbox.get("consumed", 0), message_id, text, False)
		return "closed"

	async def chat(
		self,
		message: str,
		session_id: str = "",
		llm_options: dict | None = None,
		run_options: dict | None = None,
		metadata: dict | None = None,
	) -> str:
		"""Run a turn and return the final reply. 执行一轮对话并返回最终回复。"""
		return await _final_text(
			self._execute_stream(
				user_message=message,
				session_id=session_id,
				stream=False,
				context=RunContext(llm_options=llm_options, run_options=run_options, metadata=metadata),
			)
		)

	async def chat_with_messages(
		self,
		messages: list[dict],
		session_id: str = "",
		llm_options: dict | None = None,
		run_options: dict | None = None,
		metadata: dict | None = None,
	) -> str:
		"""Run a turn from structured messages. 使用结构化消息执行对话。"""
		user_msg = extract_last_user_message(messages)
		return await _final_text(
			self._execute_stream(
				user_message=user_msg,
				inject_messages=messages,
				session_id=session_id,
				stream=False,
				context=RunContext(llm_options=llm_options, run_options=run_options, metadata=metadata),
			)
		)

	def stream(
		self,
		message: str,
		session_id: str = "",
		llm_options: dict | None = None,
		run_options: dict | None = None,
		metadata: dict | None = None,
	) -> AsyncGenerator[Event, None]:
		"""Stream the events of one turn. 逐个返回一轮对话的事件。"""
		return self._execute_stream(
			user_message=message,
			session_id=session_id,
			context=RunContext(llm_options=llm_options, run_options=run_options, metadata=metadata),
		)

	def stream_with_messages(
		self,
		messages: list[dict],
		session_id: str = "",
		llm_options: dict | None = None,
		run_options: dict | None = None,
		metadata: dict | None = None,
	) -> AsyncGenerator[Event, None]:
		"""Stream a turn from structured messages. 使用结构化消息执行流式对话。"""
		user_msg = extract_last_user_message(messages)
		return self._execute_stream(
			user_message=user_msg,
			inject_messages=messages,
			session_id=session_id,
			context=RunContext(llm_options=llm_options, run_options=run_options, metadata=metadata),
		)

	async def fork_run(self, run_id: str, checkpoint_id: str, *, metadata: dict | None = None) -> ForkedRun:
		"""Create an independent run at an exact stored cut. 从指定的持久化切点创建独立运行。"""
		store = self._services.checkpoint_store
		if store is None:
			raise ValueError("CheckpointStore is required for fork")
		checkpoint = next((cp for cp in await store.list(run_id) if cp.id == checkpoint_id), None)
		if checkpoint is None:
			raise ValueError("Fork checkpoint not found in source run")
		state = checkpoint.state
		meta = state.get("metadata", {})
		caller = {**self._metadata, **dict_or_empty(metadata, "metadata")}
		if meta.get("agent_name") != self.registered_name:
			raise ValueError("Fork checkpoint belongs to another agent")
		if conflict := checkpoint_owner_conflict(state.get("owner", {}), caller, exact=True):
			raise ValueError(conflict)
		if reason := checkpoint.fork_blocker:
			raise ValueError(reason)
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
			if await store.latest(branch.run_id) is not None:
				raise ValueError("Generated branch run ID already exists")
			checkpoint_saved = False
			try:
				await store.save(seed)
				checkpoint_saved = True
			finally:
				if not checkpoint_saved and (exc := sys.exception()):
					rollback_error = await self._rollback_fork(branch, store)
					attach_fork_failure(exc, _fork_failure(attempt, exc, rollback_error, None, False))
			session_saved = False
			try:
				await self._session_manager.replace_history(branch.session_id, seed.state["messages"])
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

	async def discard_fork(self, failure: ForkFailure) -> ForkCleanupResult:
		"""Clean a failed fork after storage recovers. 存储恢复后清理失败的分叉。"""
		if not isinstance(failure, ForkFailure):
			raise TypeError("failure must be a ForkFailure")
		errors: list[str] = []
		operations = {"session": self._session_manager.remove(failure.branch_session_id)}
		store = self._services.checkpoint_store
		if store is None:
			errors.append("checkpoint store is not configured")
		else:
			operations["checkpoint"] = store.delete_run(failure.branch_run_id)
		results = await asyncio.gather(*operations.values(), return_exceptions=True)
		removed = set()
		for name, result in zip(operations, results):
			if isinstance(result, BaseException) and not isinstance(result, Exception):
				raise result
			if isinstance(result, Exception):
				errors.append(f"{name}: {type(result).__name__}: {result}")
			else:
				removed.add(name)
		checkpoint_removed, session_removed = "checkpoint" in removed, "session" in removed
		return ForkCleanupResult(
			branch_run_id=failure.branch_run_id,
			branch_session_id=failure.branch_session_id,
			cleaned=checkpoint_removed and session_removed,
			checkpoint_removed=checkpoint_removed,
			session_removed=session_removed,
			errors=tuple(errors),
		)

	async def resume(
		self,
		run_id: str,
		message: str = "",
		llm_options: dict | None = None,
		run_options: dict | None = None,
		metadata: dict | None = None,
	) -> str:
		"""Resume a checkpoint and return the final reply. 从检查点恢复并返回最终回复。"""
		return await _final_text(self.resume_stream(run_id, message, llm_options, run_options, metadata))

	def resume_stream(
		self,
		run_id: str,
		message: str = "",
		llm_options: dict | None = None,
		run_options: dict | None = None,
		metadata: dict | None = None,
	) -> AsyncIterator[Event]:
		"""Stream events from a resumed workflow. 逐个返回恢复执行产生的事件。"""
		self._validate_resume_metadata(run_id, metadata, run_options)
		request = WorkflowResumeRequest(
			run_id=run_id,
			message=message,
			handler=lambda plan: self._resume_from_workflow_plan(plan, message, llm_options, run_options, metadata),
			checkpoint_store=self._services.checkpoint_store,
			metadata=dict_or_empty(metadata, "metadata"),
		)
		return self._claimed_stream(
			run_id,
			lambda: self._workflow_runtime.resume(request),
			RunOptions.from_dict(run_options).interaction_channel,
		)

	async def _resume_from_workflow_plan(
		self,
		plan: WorkflowResumePlan,
		message: str = "",
		llm_options: dict | None = None,
		run_options: dict | None = None,
		metadata: dict | None = None,
	) -> AsyncIterator[Event]:
		"""Restore the selected run and its session. 还原工作流选定的运行和会话。"""
		if plan.kind in {"handler", "missing"} and not plan.snapshot:
			yield Event.error("CheckpointStore is required for resume")
			return
		owner = plan.snapshot.get("metadata", {}).get("agent_name")
		if owner and owner != self.registered_name:
			raise ValueError("Checkpoint belongs to another agent")
		run_id = plan.run_id
		session_id = plan.session_id
		async with self._slots(session_id):
			await self._check_resume_cut(plan)
			request_metadata = {"run_id": run_id, **dict_or_empty(metadata, "metadata")}
			request = RunRequest.create(
				user_message=message,
				session_id=session_id,
				context=RunContext(llm_options=llm_options, run_options=run_options, metadata=request_metadata),
			)
			ctx = self._execution_context(request)
			executor = self._create_executor(ctx)
			replay = executor.load_resume_snapshot(run_id, plan.snapshot, message=message, resume_metadata=metadata)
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
				await self._save_session(session_id, executor)
		yield event

	async def _check_resume_cut(self, plan: WorkflowResumePlan) -> None:
		store = self._services.checkpoint_store
		if store and (snapshot_id := plan.metadata.get("checkpoint_id")):
			current = await store.latest(plan.run_id)
			if (
				current is None
				or current.id != snapshot_id
				or current.sequence != plan.snapshot.get("sequence", current.sequence)
			):
				raise ValueError("Checkpoint changed while waiting for a slot. Retry resume")

	async def call_host_operation(self, operation: str, session_id: str) -> object:
		"""Run declared host operations under lifecycle ownership. 在生命周期管理下执行声明的宿主操作。"""
		return await self._streams.call(lambda: self._host_operation(operation, session_id))

	async def _host_operation(self, operation: str, session_id: str) -> object:
		if not session_id or not session_id.strip():
			raise ValueError("session_id must be nonempty")
		providers = [p for p in self._plugin_manager.plugins if operation in p.host_operations]
		if len(providers) != 1:
			raise ValueError(f"Host operation {operation} requires exactly one loaded provider")
		provider = providers[0]
		ctx = ExecutionContext(services=self._services)
		ctx.state.metadata.update(agent_name=self.registered_name, session_id=session_id)
		with self._scope.require(MODEL_RUN)(ctx, self._plugin_manager):
			if operation in provider.exclusive_host_operations:
				async with self._session_gate.exclusive(session_id):
					return await provider.call_host_operation(operation, ctx)
			return await provider.call_host_operation(operation, ctx)

	async def get_session(self, session_id: str) -> Session | None:
		return await self._session_manager.get(session_id)

	async def reset_session(self, session_id: str = "") -> None:
		"""Reset one session, or all sessions for an empty ID. 重置指定会话，空 ID 清除全部会话。"""
		async with self._session_gate.reset(session_id):
			for plugin in self._plugin_manager.plugins:
				await plugin.on_session_reset(self.registered_name, session_id)
			if session_id:
				await self._session_manager.remove(session_id)
			else:
				await self._session_manager.clear()

	async def rewind_session(self, session_id: str, *, before_run_id: str) -> RewindResult:
		"""Restore a session to the history loaded before one run. 将会话恢复到某次运行开始前的历史。"""
		if not isinstance(session_id, str) or not session_id.strip():
			raise ValueError("session_id must be a nonempty string")
		if not isinstance(before_run_id, str) or not before_run_id.strip():
			raise ValueError("before_run_id must be a nonempty string")
		history = await self._rewind_history(session_id, before_run_id)
		if history is None:
			raise ValueError("No rewind record for this run")
		validate_history(history)
		async with self._session_gate.reset(session_id):
			for plugin in self._plugin_manager.plugins:
				await plugin.on_session_rewind(self.registered_name, session_id, before_run_id)
			previous = await self._session_manager.replace_history(session_id, history)
		return RewindResult(max(0, previous - len(history)), len(history))

	async def can_rewind(self, session_id: str, before_run_id: str) -> bool:
		"""Report whether a run has a usable rewind record. 返回该运行是否有可用的回退记录。"""
		if not session_id or not before_run_id or self._services.checkpoint_store is None:
			return False
		history = await self._rewind_history(session_id, before_run_id)
		if history is None:
			return False
		try:
			validate_history(history)
		except ValueError:
			return False
		return True

	async def _rewind_history(self, session_id: str, before_run_id: str) -> list[dict] | None:
		"""Find the session history recorded when one run started. 查找某次运行开始时记录的会话历史。"""
		store = self._services.checkpoint_store
		if store is None:
			return None
		for checkpoint in await store.list(before_run_id):
			state = checkpoint.state
			if state.get("phase") != "start":
				continue
			meta = state.get("metadata", {})
			if meta.get("session_id") != session_id or meta.get("agent_name") != self.registered_name:
				continue
			history = state.get("history_start")
			if isinstance(history, list):
				return history
		return None

	@asynccontextmanager
	async def _slots(self, session_id: str) -> AsyncIterator[None]:
		async with self._engine_limiter.slot(), self._agent_limiter.slot(), self._session_gate.slot(session_id):
			yield

	async def close(self) -> None:
		self.stop_admission()
		if self._close_task is None or self._close_task.done() and self._close_task.exception() is not None:
			self._close_task = asyncio.create_task(self._close_resources())
		await asyncio.shield(self._close_task)

	def check_shutdown(self) -> None:
		self._streams.check_shutdown()

	def stop_admission(self) -> None:
		"""Reject new runs before shutdown starts awaiting resources. 关闭开始等待资源前拒绝新运行。"""
		self._streams.stop_admission()

	async def _close_resources(self) -> None:
		await self._scope.close()
		if self._release is not None:
			await self._release()

	def _execute_stream(
		self,
		user_message: str,
		session_id: str = "",
		inject_messages: list[dict] | None = None,
		stream: bool = True,
		*,
		context: RunContext | None = None,
	) -> AsyncGenerator[Event, None]:
		"""Process input and write back the session before delivering the terminal event. 处理输入，在终止事件前写回会话。"""
		context = context if context is not None else RunContext()
		request = RunRequest.create(
			user_message=user_message,
			session_id=session_id,
			stream=stream,
			messages=inject_messages,
			context=context,
		)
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
			channel.bind(run_id)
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
				if isinstance(sys.exception(), (asyncio.CancelledError, CancelledError, GeneratorExit)):
					reason = "run_cancelled"
				channel.close(reason)
		yield event

	async def _execute_request(self, request: RunRequest) -> AsyncGenerator[Event, None]:
		async with self._slots(request.session_id):
			ctx = self._execution_context(request)
			executor = self._create_executor(ctx)
			raw_messages = (
				request.messages
				if request.messages is not None
				else [{"role": "user", "content": request.user_message}]
			)
			processed = await self._process_input(raw_messages, request.session_id)
			processed.messages = normalize_multimodal_messages(processed.messages)
			effective_user_message = extract_last_user_message(processed.messages) or request.user_message
			if processed.artifacts:
				ctx.state.metadata["input_artifacts"] = processed.artifacts
			if processed.metadata:
				ctx.state.metadata["input_metadata"] = processed.metadata
			if request.session_id:
				session = await self._session_manager.get_or_create(request.session_id)
				self._session_manager.restore_context(session, executor.message_store)
				executor.mark_history_start(session.messages)
			if processed.messages:
				executor.message_store.extend(processed.messages)
				executor.skip_user_init = True
				ctx.add_image_tokens(processed.messages)
			async with aclosing(executor.run_stream(effective_user_message)) as events:
				async for event in events:
					if event.type in TERMINAL_EVENTS:
						break
					yield event
			await self._save_session(request.session_id, executor)
		yield event

	async def _save_session(self, session_id: str, executor: ExecutorPort) -> None:
		if session_id:
			session = await self._session_manager.get_or_create(session_id)
			session.messages = executor.message_store.get_all()
			await self._session_manager.save(session_id)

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

	@staticmethod
	def _validate_resume_metadata(run_id: str, metadata: dict | None, run_options: dict | None) -> None:
		metadata_run_id = context_run_id(dict_or_empty(metadata, "metadata"))
		option_run_id = context_run_id(dict_or_empty(run_options, "run_options"))
		if metadata_run_id and metadata_run_id != run_id:
			raise ValueError("metadata.run_id conflicts with resume run_id")
		if option_run_id and option_run_id != run_id:
			raise ValueError("run_options.run_id conflicts with resume run_id")

	async def _process_input(self, messages: list[dict[str, Any]], session_id: str) -> InputProviderResult:
		context = {
			"agent_name": self.registered_name,
			"session_id": session_id,
			"workspace": self._runtime.workspace,
		}
		return await self._input_provider.process(messages, context)

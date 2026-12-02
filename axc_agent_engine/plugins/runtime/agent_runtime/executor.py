"""Run lifecycle and strategy dispatch. 管理执行生命周期与策略分发。"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncGenerator, Awaitable
from contextlib import aclosing
from copy import deepcopy
from dataclasses import replace
from functools import cached_property
from sys import exception

from axc_agent_engine.extensions.agent_ports import HookManagerPort as PluginManager
from axc_agent_engine.extensions.checkpoint import CheckpointStatus
from axc_agent_engine.extensions.errors import ExecutionCancelledError, HostActionRequiredError, StateConflictError
from axc_agent_engine.extensions.events import TERMINAL_EVENTS, Event, EventType
from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.run_context import checkpoint_owner_conflict
from axc_agent_engine.extensions.runtime_ports import MessageStorePort as MessageStore
from axc_agent_engine.extensions.runtime_ports import ModelCallerPort as LLMCaller
from axc_agent_engine.extensions.runtime_ports import ToolRegistryPort as ToolRegistry
from axc_agent_engine.extensions.runtime_services import MESSAGE_STORE_FACTORY, MODEL_RUN
from axc_agent_engine.extensions.strategy import (
	ExecutionLoop,
	ExecutionStrategyPlugin,
)
from axc_agent_engine.plugin_support.messages import extract_last_user_message
from axc_agent_engine.plugin_support.streams import stream_until
from axc_agent_engine.plugins.runtime.agent_runtime.execution_run import (
	CheckpointRecorder,
	ExecutionRunLifecycle,
	StreamLLMBridge,
)
from axc_agent_engine.plugins.runtime.agent_runtime.runtime.inbox import RunInbox
from axc_agent_engine.plugins.runtime.agent_runtime.strategy_runtime import BoundStrategyRuntime
from axc_agent_engine.plugins.runtime.agent_runtime.strategy_selection import select_strategy


class Executor:
	"""Drive a request-scoped loop. 驱动单次请求的执行循环。"""

	def __init__(
		self,
		llm_caller: LLMCaller,
		registry: ToolRegistry,
		plugin_manager: PluginManager,
		ctx: ExecutionContext,
		strategy: ExecutionStrategyPlugin | None = None,
	) -> None:
		from axc_agent_engine.extensions.execution_hooks import current_execution_hooks

		registry = current_execution_hooks().registry(registry)
		self._pm = plugin_manager
		self._ctx = ctx
		self._messages = ctx.services.require(MESSAGE_STORE_FACTORY)()
		self._checkpoint_recorder = CheckpointRecorder(ctx, self._messages)
		self._lifecycle = ExecutionRunLifecycle(plugin_manager, ctx)
		stream_bridge = StreamLLMBridge(llm_caller, ctx)
		self._strategy = strategy if strategy is not None else select_strategy(plugin_manager.plugins, "")[0]
		self._runtime = BoundStrategyRuntime(
			llm_caller,
			registry,
			plugin_manager,
			ctx,
			self._messages,
			stream_bridge,
			self._save_strategy_checkpoint,
		)
		self._strategy_state: dict | None = None
		self._run_id = ""
		self._inbox = RunInbox(self._messages, self._persist_control)
		ctx.runtime.inbox = self._inbox
		self._writes: dict[str, dict] = {}
		self._settled: set[str] = set()
		if ctx.services.checkpoint_store is not None:
			ctx.runtime.before_write = self._before_write
			ctx.runtime.after_write = self._settled.add
		self._restored_from_checkpoint = False
		self.skip_user_init: bool = False
		self._history_start: list[dict] | None = None

	@cached_property
	def _loop(self) -> ExecutionLoop:
		return self._strategy.create_loop(self._runtime)

	@property
	def message_store(self) -> MessageStore:
		return self._messages

	def mark_history_start(self, messages: list[dict]) -> None:
		"""Record the session history loaded before this run. 记录本次运行开始前载入的会话历史。"""
		self._history_start = deepcopy(messages)

	def load_resume_snapshot(
		self,
		run_id: str,
		snapshot: dict,
		*,
		message: str = "",
		resume_metadata: dict | None = None,
	) -> Event | None:
		"""Validate and restore a workflow snapshot. 校验并还原工作流快照。"""
		self._run_id = run_id
		self._ctx.state.metadata["run_id"] = run_id
		if snapshot.get("unsettled_writes"):
			raise HostActionRequiredError(
				f"Tool outcome requires reconciliation before resume: {snapshot['unsettled_writes']}"
			)
		self._inbox.restore(snapshot.get("inbox", {}), message=message)
		self._restore_identity(snapshot, resume_metadata or {})
		self._strategy_state = self._strategy.restore_state(snapshot)
		self._checkpoint_recorder.sequence = snapshot.get("sequence", 0)
		self._checkpoint_recorder.forked_from = snapshot.get("forked_from")
		current_round = snapshot.get("current_round", 0)
		input_tokens = snapshot.get("input_tokens", 0)
		output_tokens = snapshot.get("output_tokens", 0)
		if any(type(n) is not int or n < 0 for n in (current_round, input_tokens, output_tokens)):
			raise ValueError("Checkpoint round and token counts must be nonnegative integers")
		self._ctx.state.current_round = current_round
		self._ctx.state.total_input_tokens = input_tokens
		self._ctx.state.total_output_tokens = output_tokens
		self._messages.restore_history(snapshot.get("messages", []))
		self._ctx.config = replace(self._ctx.config, system_prompt=snapshot["system_prompt"])
		self._restored_from_checkpoint = True
		if "result" in snapshot:
			if self._inbox.pending():
				self._strategy_state = None
			else:
				event = Event.done(
					snapshot["result"], {"usage": _usage_metadata(self._ctx), **snapshot["result_metadata"]}
				)
				self._add_receipts(event)
				return event
		return None

	def _restore_identity(self, snapshot: dict, resume_metadata: dict) -> None:
		metadata = snapshot.get("metadata", {})
		if not isinstance(metadata, dict):
			raise TypeError("Invalid checkpoint metadata")
		owner = snapshot.get("owner", {})
		supplied = {**self._ctx.state.metadata, **resume_metadata}
		if snapshot.get("forked_from"):
			branch_conflict = checkpoint_owner_conflict(owner, supplied, exact=True)
			if branch_conflict:
				if branch_conflict.startswith("Checkpoint has no owner"):
					raise StateConflictError(branch_conflict)
				raise StateConflictError("Branch requires the original tenant and user")
		if conflict := checkpoint_owner_conflict(owner, supplied):
			if conflict.startswith("Checkpoint belongs"):
				conflict = f"{conflict}. Supply original resume metadata"
			raise StateConflictError(conflict)
		scopes = snapshot.get("plugin_scopes", {})
		if snapshot.get("forked_from"):
			identity = {**supplied, **metadata}
			resolved = self._pm.fork_scopes(scopes, identity, identity, snapshot.get("session_seed"))
			if resolved != scopes:
				raise ValueError("Resume cannot change stored plugin scopes")
			self._ctx.runtime.plugin_scopes = resolved
		else:
			self._pm.validate_scopes(scopes)
			self._ctx.runtime.plugin_scopes = dict(scopes)
		self._ctx.state.metadata.update(owner)
		for key, value in metadata.items():
			if key != "run_id" and value not in ("", None):
				self._ctx.state.metadata[key] = value

	async def run_stream(self, user_message: str) -> AsyncGenerator[Event, None]:
		"""Stream a run and persist its terminal state. 输出运行事件并保存终止状态。"""
		self._run_id = self._ctx.state.metadata.get("run_id") or uuid.uuid4().hex[:16]
		self._ctx.state.metadata["run_id"] = self._run_id
		run_control = self._ctx.services.run_control
		task = asyncio.current_task()
		store = self._ctx.services.checkpoint_store
		if (
			store is not None
			and not self._restored_from_checkpoint
			and await store.find_latest_checkpoint(self._run_id)
		):
			raise StateConflictError(
				f"Run {self._run_id} already has a checkpoint. Use resume_run or choose a new run ID"
			)
		parent = run_control.token(self._ctx.state.metadata.get("parent_run_id", "")) if run_control else None
		if run_control:
			token = run_control.register(self._run_id, self._ctx, task)
			if parent:
				parent.add_child(token)
				if parent.cancelled:
					token.cancel(parent.reason)
		completed = False
		try:
			async with aclosing(self._run(user_message)) as events:
				async for event in events:
					while self._ctx.runtime.pending_events:
						yield self._ctx.runtime.pending_events.pop(0)
					if event.type in TERMINAL_EVENTS:
						break
					yield event
			await self._record_terminal(event)
			completed = True
		finally:
			failure = None if completed else exception()
			try:
				if isinstance(failure, Exception):
					while self._ctx.runtime.pending_events:
						yield self._ctx.runtime.pending_events.pop(0)
				if isinstance(failure, (GeneratorExit, Exception)):
					await _finish_cleanup(self._record_stream_failure(failure), failure)
			finally:
				if parent:
					parent.remove_child(self._run_id)
				if run_control:
					run_control.unregister(self._run_id, self._ctx, task)

		yield event

	async def _record_stream_failure(self, failure: BaseException) -> None:
		if isinstance(failure, GeneratorExit):
			await self._save_checkpoint(
				"execution", CheckpointStatus.INTERRUPTED, {"phase": "cancelled", "error": "stream closed"}
			)
		elif isinstance(failure, Exception):
			await self._save_checkpoint(
				"execution", CheckpointStatus.FAILED, {"phase": "exception", "error": str(failure)}
			)
			await self._lifecycle.error(failure)

	async def _run(self, message: str) -> AsyncGenerator[Event, None]:
		with self._ctx.services.require(MODEL_RUN)(self._ctx, self._pm):
			async with aclosing(self._run_bound(message)) as events:
				async for event in events:
					yield event

	async def _run_bound(self, message: str) -> AsyncGenerator[Event, None]:
		result = error = ""
		completed = False
		try:
			restoring = self._restored_from_checkpoint
			await self._start(message)
			state = deepcopy(self._strategy_state)
			if restoring:
				message = await self._resume_message(message, state)
			timeout = self._ctx.config.total_timeout
			deadline = self._runtime.started_at + timeout if timeout else None
			while True:
				stream = stream_until(
					self._loop.run(message, state), deadline, Event.error(f"总执行超时（{timeout}s）")
				)
				async with aclosing(stream) as events:
					async for event in events:
						if event.type in TERMINAL_EVENTS:
							break
						yield event
					else:
						raise RuntimeError(f"Strategy {self._strategy.name} ended without a terminal event")
				if event.type != EventType.DONE:
					break
				followup = await self._inbox.take(finish=True, progress={"strategy_state": None})
				if not followup:
					break
				state = None
				message = "\n".join(followup)
				self._strategy_state = None

			if event.type == EventType.DONE:
				result = await self._lifecycle.complete(event.content)
				event = Event.done(result, {**event.metadata, "usage": _usage_metadata(self._ctx)})
			else:
				error = event.content
			completed = True
		except (asyncio.CancelledError, ExecutionCancelledError) as exc:
			error = str(exc) or self._ctx.state.cancel_reason or "cancelled"
			self._ctx.cancel(error)
			event = Event.cancelled(error, {"usage": _usage_metadata(self._ctx)})
			completed = True
		finally:
			failure = None if completed else exception()
			if isinstance(failure, Exception):
				error = str(failure)
			self._inbox.open = False
			await _finish_cleanup(self._lifecycle.end(result, error), failure)
		event.metadata["usage"] = _usage_metadata(self._ctx)
		yield event

	async def _resume_message(self, message: str, state: dict | None) -> str:
		"""Admit resume input at the strategy's declared boundary. 在策略声明的边界接纳恢复输入。"""
		if (state is None or not self._strategy.defer_resume_input) and (pending := await self._inbox.take()):
			return "\n".join(pending)
		return message or extract_last_user_message(self._messages.get_all())

	async def _record_terminal(self, event: Event) -> None:
		if event.type == EventType.DONE:
			status = CheckpointStatus.COMPLETED
			fields = {
				"phase": "done",
				"forkable": True,
				"result": event.content,
				"result_metadata": event.metadata,
				"usage": event.metadata["usage"],
			}
		elif event.type == EventType.ERROR:
			status = CheckpointStatus.FAILED
			fields = {"phase": "error", "error": event.content}
		else:
			status = CheckpointStatus.INTERRUPTED
			fields = {"phase": "cancelled", "error": event.content}

		self._add_receipts(event)
		await self._save_checkpoint("execution", status, fields)

	def _add_receipts(self, event: Event) -> None:
		if self._inbox.consumed:
			event.metadata["processed_message_ids"] = list(self._inbox.entries)[: self._inbox.consumed]
		if pending := self._inbox.pending():
			event.metadata["unprocessed_message_ids"] = list(self._inbox.entries)[-len(pending) :]

	async def _start(self, user_message: str) -> None:
		self._runtime.started_at = asyncio.get_running_loop().time()
		restoring = self._restored_from_checkpoint
		self._restored_from_checkpoint = False
		if not restoring:
			self._ctx.state.current_round = 0
			self._init_messages(user_message)
		await self._lifecycle.start()
		if not restoring:
			self._messages.upsert_plugin_context(self._pm.collect_context(self._ctx))
		start_fields: dict = {"phase": "start"}
		if self._history_start is not None:
			start_fields["history_start"] = deepcopy(self._history_start)
		await self._save_checkpoint("execution", CheckpointStatus.RUNNING, start_fields)

	async def _save_strategy_checkpoint(self, kind: str, status: CheckpointStatus, fields: dict | None) -> None:
		fields = fields or {}
		reserved = fields.keys() & {
			"run_id",
			"kind",
			"messages",
			"system_prompt",
			"cursor",
			"usage",
			"payload",
			"metadata",
			"strategy",
			"state_version",
			"inbox",
			"unsettled_writes",
			"plugin_scopes",
			"fork_state",
			"owner",
		}
		if reserved:
			raise ValueError(f"Checkpoint fields reserved by the engine: {sorted(reserved)}")
		if "forkable" in fields and not isinstance(fields["forkable"], bool):
			raise ValueError("forkable must be a bool")
		state = fields.get("strategy_state")
		if state is not None and not isinstance(state, dict):
			raise ValueError("strategy_state must be a dict or None")
		await self._save_checkpoint(kind, status, fields)

	async def _save_checkpoint(self, kind: str, status: CheckpointStatus, extra_state: dict | None = None) -> None:
		"""Persist progress through the host checkpoint store. 将进度保存到宿主检查点存储。"""
		async with self._inbox.lock:
			fields = dict(extra_state or {})
			phase = fields.get("phase")
			step = fields.pop("settled_step", None)
			cleared = {
				key
				for key in self._settled
				if phase in {"done", "strategy_saved"}
				or (step is not None or phase == "round_end")
				and self._writes[key]["step_id"] == step
			}
			remaining = {key: value for key, value in self._writes.items() if key not in cleared}
			await self._persist(kind, status, fields, remaining)
			self._writes = remaining
			self._settled.difference_update(cleared)

	async def _before_write(self, call_id: str, name: str, step_id: int | None) -> None:
		async with self._inbox.lock:
			if call_id in self._writes:
				raise ValueError(f"Duplicate outstanding tool call ID: {call_id}")
			writes = {**self._writes, call_id: {"name": name, "step_id": step_id}}
			await self._persist("execution", CheckpointStatus.RUNNING, {"phase": "control"}, writes)
			self._writes = writes

	async def _persist_control(self, progress: dict | None = None) -> None:
		await self._persist(
			"execution", CheckpointStatus.RUNNING, {"phase": "control", **(progress or {})}, self._writes
		)

	async def _persist(self, kind: str, status: CheckpointStatus, fields: dict, writes: dict) -> None:
		from axc_agent_engine.extensions.execution_hooks import current_execution_hooks

		current_execution_hooks().checkpoint(fields)
		state = deepcopy(fields["strategy_state"]) if "strategy_state" in fields else self._strategy_state
		if fields.pop("forkable", False) and self._ctx.services.checkpoint_store is not None and not writes:
			fields.update(self._pm.fork_checkpoint_fields(self._ctx))
		if self._inbox.entries:
			fields["inbox"] = self._inbox.snapshot()
		if writes:
			fields["unsettled_writes"] = writes
		fields.update(
			strategy=self._strategy.name,
			state_version=self._strategy.state_version,
			strategy_state=state,
		)
		await self._checkpoint_recorder.save(self._run_id, kind, status, fields)
		self._strategy_state = state

	def _init_messages(self, user_message: str) -> None:
		"""Build the initial run history. 构建本次运行的初始消息历史。"""
		self._messages.init_system_prompt(self._ctx.config.system_prompt)
		if not self.skip_user_init:
			user_msg = {"role": "user", "content": user_message}
			self._messages.append(user_msg)
			self._ctx.add_image_tokens([user_msg])


def _usage_metadata(ctx: ExecutionContext) -> dict[str, int]:
	return {
		"input_tokens": ctx.state.total_input_tokens,
		"output_tokens": ctx.state.total_output_tokens,
		"total_tokens": ctx.state.total_input_tokens + ctx.state.total_output_tokens,
	}


async def _finish_cleanup(operation: Awaitable[None], original: BaseException | None) -> None:
	"""Report cleanup failures without replacing the original cause. 清理错误不覆盖原始原因。"""
	result = (await asyncio.gather(operation, return_exceptions=True))[0]
	if not isinstance(result, BaseException):
		return
	if original is None:
		raise result
	if isinstance(original, Exception):
		raise BaseExceptionGroup("Execution and cleanup failed", [original, result]) from None
	original.add_note(f"Cleanup also failed: {type(result).__name__}: {result}")

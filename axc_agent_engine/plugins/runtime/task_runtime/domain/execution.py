"""The typed boundary between task scheduling and Agent execution. 任务调度与 Agent 执行的类型化边界。"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Protocol

from axc_agent_engine.extensions.errors import ExecutionCancelledError
from axc_agent_engine.extensions.run_request import RunOptions
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import TaskBinding, current_binding
from axc_agent_engine.plugins.runtime.task_runtime.domain.context import PreparedTask
from axc_agent_engine.plugins.runtime.task_runtime.errors import (
	InvalidTaskError,
	TaskConflictError,
	TaskErrorCode,
	TaskExecutionError,
	TaskNotFoundError,
)
from axc_agent_engine.plugins.runtime.task_runtime.models import TaskLease, TaskRecord, TaskResult
from axc_agent_engine.plugins.runtime.task_runtime.resources import (
	TaskAgentResolver,
	TaskRunIdentity,
	TaskRunOptionsFactory,
)


@dataclass(frozen=True)
class TaskExecution:
	record: TaskRecord
	lease: TaskLease
	prepared: PreparedTask


class TaskExecutor(Protocol):
	async def require_agent(self, agent_name: str) -> None: ...
	async def execute(self, execution: TaskExecution) -> TaskResult: ...


class AgentTaskExecutor:
	"""Preserve terminal semantics and structured output. 保留终止语义和结构化输出。"""

	def __init__(
		self,
		agent_getter: Callable[[str], Any],
		run_options: TaskRunOptionsFactory | None = None,
		agent_resolver: TaskAgentResolver | None = None,
	) -> None:
		self._agent_getter = agent_getter
		self._run_options = run_options
		self._agent_resolver = agent_resolver

	async def require_agent(self, agent_name: str) -> None:
		await self._resolve_agent(agent_name)

	async def _resolve_agent(self, agent_name: str):
		agent = (
			self._agent_getter(agent_name) if self._agent_resolver is None else await self._agent_resolver(agent_name)
		)
		if agent is None:
			raise TaskNotFoundError(TaskErrorCode.MISSING_REFERENCE, f"Agent not registered: {agent_name}")
		return agent

	async def execute(self, execution: TaskExecution) -> TaskResult:
		from axc_agent_engine.extensions.events import TERMINAL_EVENTS, EventType

		agent = await self._resolve_agent(execution.record.contract.agent_name)
		attempt = execution.record.attempts[-1]
		stream = agent.stream_run(
			execution.prepared.prompt,
			session_id=attempt.attempt_id,
			options=self._options(
				TaskRunIdentity(
					execution.lease.scope_id,
					execution.lease.task_id,
					await _root_task_id(execution.record),
					attempt.attempt_id,
					attempt.run_id,
					"execution",
				)
			),
		)
		terminal = None
		try:
			async for event in stream:
				if event.type in TERMINAL_EVENTS:
					terminal = event
					break
		finally:
			await stream.aclose()
		if terminal is None:
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Agent stream ended without a terminal event")
		if terminal.type == EventType.CANCELLED:
			raise ExecutionCancelledError(terminal.content)
		if terminal.type == EventType.ERROR:
			raise TaskExecutionError(terminal.content)
		from axc_agent_engine.plugins.runtime.task_runtime.domain.result_tools import submission_state

		state = await submission_state()
		if state is not None and state.proposed_result is not None:
			return state.proposed_result
		if state is not None and state.result_submissions >= execution.record.contract.policy.max_result_submissions:
			raise TaskConflictError(TaskErrorCode.SUBMISSION_LIMIT, "Result submission retry limit exceeded")
		raise TaskConflictError(TaskErrorCode.NO_RESULT, "未提交结果 (no result submitted via submit_task_result)")

	def _options(self, identity: TaskRunIdentity) -> RunOptions:
		options = RunOptions() if self._run_options is None else self._run_options(identity)
		if not isinstance(options, RunOptions):
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Task run options factory must return RunOptions")
		if options.run_id is not None and options.run_id != identity.run_id:
			raise InvalidTaskError(
				TaskErrorCode.INVALID_CONTRACT, f"Host options cannot change task {identity.task_id} run identity"
			)
		metadata = {
			**options.metadata,
			"task_id": identity.task_id,
			"attempt_id": identity.attempt_id,
			"task_scope_id": identity.scope_id,
		}
		if identity.kind == "reconciliation":
			metadata["reconciliation_run_id"] = identity.run_id
		return replace(options, run_id=identity.run_id, metadata=metadata)

	async def reconcile(self, binding: TaskBinding) -> None:
		from axc_agent_engine.extensions.events import TERMINAL_EVENTS, EventType

		agent = await self._resolve_agent(binding.contract.agent_name)
		stream = agent.stream_run(
			binding.required_prompt,
			session_id=binding.reconciliation_run_id,
			options=self._options(
				TaskRunIdentity(
					binding.lease.scope_id,
					binding.lease.task_id,
					binding.lease.task_id,
					binding.reconciliation_run_id,
					binding.reconciliation_run_id,
					"reconciliation",
				)
			),
		)
		try:
			async for event in stream:
				if event.type == EventType.ERROR:
					raise TaskExecutionError(event.content)
				if event.type == EventType.CANCELLED:
					raise ExecutionCancelledError(event.content)
				if event.type in TERMINAL_EVENTS:
					return
			raise TaskExecutionError("Reconciliation stream ended without a terminal event")
		finally:
			await stream.aclose()


async def _root_task_id(record: TaskRecord) -> str:
	if record.contract.parent_task_id is None:
		return record.contract.task_id
	binding = current_binding()
	if binding is None:
		raise TaskConflictError(TaskErrorCode.OWNERSHIP_CONFLICT, "Child run identity requires its task binding")

	def root(tx):
		binding.authority(tx)
		current = tx.task(record.contract.task_id)
		while current.contract.parent_task_id is not None:
			current = tx.task(current.contract.parent_task_id)
		return current.contract.task_id

	return await binding.service.store.transact(record.contract.scope_id, root)

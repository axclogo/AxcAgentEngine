"""The typed boundary between task scheduling and Agent execution. 任务调度与 Agent 执行的类型化边界。"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from axc_agent_engine.tasks.binding import TaskBinding, current_binding
from axc_agent_engine.tasks.context import PreparedTask
from axc_agent_engine.tasks.contracts import TaskLease, TaskRecord, TaskResult
from axc_agent_engine.tasks.errors import TaskError, TaskErrorCode


@dataclass(frozen=True)
class TaskExecution:
	record: TaskRecord
	lease: TaskLease
	prepared: PreparedTask


@dataclass(frozen=True)
class TaskRunIdentity:
	scope_id: str
	task_id: str
	root_task_id: str
	attempt_id: str
	run_id: str
	kind: Literal["execution", "reconciliation"]


TaskRunOptionsFactory = Callable[[TaskRunIdentity], dict]


class TaskExecutor(Protocol):
	def require_agent(self, agent_name: str) -> None: ...
	async def execute(self, execution: TaskExecution) -> TaskResult: ...


class AgentTaskExecutor:
	"""Preserve terminal semantics and structured output. 保留终止语义和结构化输出。"""

	def __init__(self, agent_getter: Callable[[str], Any], run_options: TaskRunOptionsFactory | None = None) -> None:
		self._agent_getter = agent_getter
		self._run_options = run_options

	def require_agent(self, agent_name: str) -> None:
		if self._agent_getter(agent_name) is None:
			raise TaskError(TaskErrorCode.MISSING_REFERENCE, f"Agent not registered: {agent_name}")

	async def execute(self, execution: TaskExecution) -> TaskResult:
		from axc_agent_engine.core.events import TERMINAL_EVENTS, EventType

		self.require_agent(execution.record.contract.agent_name)
		agent = self._agent_getter(execution.record.contract.agent_name)
		attempt = execution.record.attempts[-1]
		stream = agent.stream(
			execution.prepared.prompt,
			session_id=attempt.attempt_id,
			run_options=self._options(
				TaskRunIdentity(
					execution.lease.scope_id,
					execution.lease.task_id,
					await _root_task_id(execution.record),
					attempt.attempt_id,
					attempt.run_id,
					"execution",
				)
			),
			metadata={
				"task_id": execution.lease.task_id,
				"attempt_id": attempt.attempt_id,
				"run_id": attempt.run_id,
				"task_scope_id": execution.lease.scope_id,
			},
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
			raise TaskError(TaskErrorCode.INVALID_CONTRACT, "Agent stream ended without a terminal event")
		if terminal.type == EventType.CANCELLED:
			raise TaskExecutionCancelled(terminal.content)
		if terminal.type == EventType.ERROR:
			raise TaskExecutionFailed(terminal.content)
		from axc_agent_engine.tasks.result_tools import submission_state

		state = await submission_state()
		if state is not None and state.proposed_result is not None:
			return state.proposed_result
		if state is not None and state.result_submissions >= execution.record.contract.policy.max_result_submissions:
			raise TaskError(TaskErrorCode.SUBMISSION_LIMIT, "Result submission retry limit exceeded")
		raise TaskError(TaskErrorCode.NO_RESULT, "未提交结果 (no result submitted via submit_task_result)")

	def _options(self, identity: TaskRunIdentity) -> dict | None:
		if self._run_options is None:
			return None
		options = self._run_options(identity)
		if not isinstance(options, dict):
			raise TypeError("Task run options factory must return a dictionary")
		if "run_id" in options and options["run_id"] != identity.run_id:
			raise ValueError("Host options cannot change the task run identity")
		return {**options, "run_id": identity.run_id}

	async def reconcile(self, binding: TaskBinding) -> None:
		from axc_agent_engine.core.events import TERMINAL_EVENTS, EventType

		self.require_agent(binding.contract.agent_name)
		agent = self._agent_getter(binding.contract.agent_name)
		stream = agent.stream(
			binding.required_prompt,
			session_id=binding.reconciliation_run_id,
			run_options=self._options(
				TaskRunIdentity(
					binding.lease.scope_id,
					binding.lease.task_id,
					binding.lease.task_id,
					binding.reconciliation_run_id,
					binding.reconciliation_run_id,
					"reconciliation",
				)
			),
			metadata={
				"task_id": binding.lease.task_id,
				"attempt_id": binding.reconciliation_run_id,
				"run_id": binding.reconciliation_run_id,
				"task_scope_id": binding.lease.scope_id,
				"reconciliation_run_id": binding.reconciliation_run_id,
			},
		)
		try:
			async for event in stream:
				if event.type == EventType.ERROR:
					raise TaskExecutionFailed(event.content)
				if event.type == EventType.CANCELLED:
					raise TaskExecutionCancelled(event.content)
				if event.type in TERMINAL_EVENTS:
					return
			raise TaskExecutionFailed("Reconciliation stream ended without a terminal event")
		finally:
			await stream.aclose()


async def _root_task_id(record: TaskRecord) -> str:
	if record.contract.parent_task_id is None:
		return record.contract.task_id
	binding = current_binding()
	if binding is None:
		raise TaskError(TaskErrorCode.OWNERSHIP_CONFLICT, "Child run identity requires its task binding")

	def root(tx):
		binding.authority(tx)
		current = tx.task(record.contract.task_id)
		while current.contract.parent_task_id is not None:
			current = tx.task(current.contract.parent_task_id)
		return current.contract.task_id

	return await binding.service.store.transact(record.contract.scope_id, root)


class TaskExecutionCancelled(RuntimeError):
	pass


class TaskExecutionFailed(RuntimeError):
	pass

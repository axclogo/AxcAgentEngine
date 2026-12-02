"""Task authority implemented at execution extension points. 在执行扩展点实现任务权限。"""

from pathlib import Path
from typing import TYPE_CHECKING

from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.execution_hooks import ExecutionHooks, InvocationHooks

if TYPE_CHECKING:
	from axc_agent_engine.extensions.strategy import ExecutionLoop, StrategyRuntime
from axc_agent_engine.extensions.checkpoint import Checkpoint
from axc_agent_engine.extensions.policy import PolicyDecision, PolicyRequest
from axc_agent_engine.extensions.programs import ProgramExecutor
from axc_agent_engine.extensions.runtime_ports import ToolRegistryPort
from axc_agent_engine.extensions.tool_call import ToolCallRuntime
from axc_agent_engine.extensions.tool_result import ToolResult
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import apply_task_binding, current_binding
from axc_agent_engine.plugins.runtime.task_runtime.domain.context import assert_required_context
from axc_agent_engine.plugins.runtime.task_runtime.domain.observations import finish_read, start_read
from axc_agent_engine.plugins.runtime.task_runtime.domain.policy import task_policy
from axc_agent_engine.plugins.runtime.task_runtime.domain.result_tools import (
	reconciliation_finished,
	submission_state,
	task_registry,
)
from axc_agent_engine.plugins.runtime.task_runtime.domain.tool_context import assert_task_receipt_budget
from axc_agent_engine.plugins.runtime.task_runtime.errors import (
	InvalidTaskError,
	TaskConflictError,
	TaskErrorCode,
	TaskHostActionRequiredError,
)
from axc_agent_engine.plugins.runtime.task_runtime.models import ToolObservation
from axc_agent_engine.plugins.runtime.task_runtime.ports import TaskTransaction
from axc_agent_engine.plugins.runtime.task_runtime.schema import content_hash


class TaskInvocation(InvocationHooks):
	def __init__(self, runtime: ToolCallRuntime, ctx: ExecutionContext) -> None:
		self.runtime, self.ctx, self.binding = runtime, ctx, current_binding()
		self.effect_id = ""
		self.read_started = False

	async def guard(self) -> None:
		if self.binding is not None:
			await self.binding.guard()

	async def before(self) -> None:
		binding, runtime = self.binding, self.runtime
		if binding is None:
			return
		assert runtime.tool_def is not None
		if runtime.tool_def.is_read_only:
			await binding.service.store.transact(
				binding.lease.scope_id,
				lambda tx: start_read(tx, binding, (runtime.tool_call_id, runtime.name, runtime.arguments)),
			)
			self.read_started = True
		elif runtime.tool_def.tracks_effects:
			self.effect_id = await binding.begin_write(runtime.name, runtime.arguments)

	async def after(self, result: ToolResult) -> None:
		if self.read_started:
			await self._record_read(result)
		if self.binding is not None and self.effect_id and result.output is not None:
			await self.binding.finish_write(self.effect_id, result.success, result.output.to_dict())

	async def _record_read(self, result: ToolResult) -> None:
		binding = self.binding
		assert binding is not None
		output = result.output.to_dict() if result.output is not None else None
		summary = (result.output.summary or result.output.context_view()) if result.output is not None else result.error

		def persist(tx: TaskTransaction) -> tuple[ToolObservation, int]:
			observation = finish_read(tx, binding, self.runtime.tool_call_id, (result.success, output, summary))
			return observation, tx.task(binding.lease.task_id).state_version

		observation, version = await binding.service.store.transact(binding.lease.scope_id, persist)
		if result.output is not None and observation.blocked_versions:
			receipt = {
				"tool_call_id": observation.tool_call_id,
				"tool_name": observation.tool_name,
				"success": observation.success,
				"started_at": observation.started_at,
				"result_hash": content_hash(output),
				"summary": summary,
			}
			if binding.reconciliation_run_id:
				receipt.update(task_id=binding.lease.task_id, state_version=version)
			result.output.context_records[f"read:{self.runtime.tool_call_id}"] = receipt


class TaskExecutionHooks(ExecutionHooks):
	def select_loop(self, strategy: str, runtime: "StrategyRuntime", settings: dict) -> "ExecutionLoop | None":
		if strategy != "por":
			return None
		from axc_agent_engine.extensions.runtime_services import REACT_LOOP_FACTORY
		from axc_agent_engine.plugins.runtime.task_runtime.contracts import TASKS
		from axc_agent_engine.plugins.runtime.task_runtime.domain.por import ContractPORLoop

		binding = current_binding()
		if binding is None:
			return None
		if binding.reconciliation_run_id or settings["mode"] != "por_first":
			return runtime.context.services.require(REACT_LOOP_FACTORY)(runtime)
		return ContractPORLoop(runtime, runtime.context.services.require(TASKS))

	def receipt_message(self, ctx: ExecutionContext) -> dict | None:
		from axc_agent_engine.plugins.runtime.task_runtime.domain.tool_context import tool_context_message

		return tool_context_message(ctx)

	def required_prompt(self, ctx: ExecutionContext) -> str:
		binding = current_binding()
		return (
			binding.required_prompt
			if binding is not None
			else ctx.runtime.extension_state.get("tasks.required_prompt", "")
		)

	def file_receipt(self, path: Path) -> dict:
		from axc_agent_engine.plugins.runtime.task_runtime.domain.effects import file_effect_receipt

		return file_effect_receipt(path)

	async def approval_preview(self, ctx: ExecutionContext, arguments: dict) -> dict:
		import asyncio

		from axc_agent_engine.plugins.runtime.task_runtime.domain.reconciliation_tool import preview_reconciliation

		runtime = ctx.runtime.plugin_states["_tool_runtime_contexts"][id(asyncio.current_task())]["runtime"]
		if runtime.name == "reconcile_task":
			return {"reconciliation": await preview_reconciliation(ctx, arguments)}
		return {}

	def program_executor(self, default: ProgramExecutor) -> ProgramExecutor:
		binding = current_binding()
		if binding is None:
			return default
		if binding.workspace is None or binding.workspace.program_executor is None:
			raise ValueError("Task programs require a host-injected workspace program executor")
		return binding.workspace.program_executor

	def prepare_context(self, ctx: ExecutionContext) -> None:
		apply_task_binding(ctx)

	def registry(self, registry: ToolRegistryPort) -> ToolRegistryPort:
		return task_registry(registry)

	def checkpoint(self, fields: dict) -> None:
		if binding := current_binding():
			fields["task_attempt"] = binding.lease.model_dump(mode="json")
			fields["resume_authority"] = "tasks"
			fields["fork_blocker"] = "Task attempts cannot be forked outside TaskRuntime reconciliation"

	def validate_resume(self, checkpoint: Checkpoint) -> None:
		if "task_attempt" in checkpoint.state:
			raise TaskHostActionRequiredError(
				TaskErrorCode.OUTCOME_UNKNOWN, "Task attempts must be reconciled through TaskRuntime"
			)
		super().validate_resume(checkpoint)

	async def guard(self) -> None:
		if binding := current_binding():
			await binding.guard()

	async def model_messages(self, ctx: ExecutionContext, messages: list[dict]) -> None:
		assert_task_receipt_budget(ctx)
		required = self.required_prompt(ctx)
		await self.guard()
		if required:
			assert_required_context(messages, required)

	def policy(self, request: PolicyRequest) -> PolicyDecision:
		return task_policy(request)

	def tool_invocation(self, runtime: ToolCallRuntime, ctx: ExecutionContext) -> InvocationHooks:
		return TaskInvocation(runtime, ctx)

	async def result_submitted(self, error: str) -> bool:
		state = await submission_state()
		if state is not None and state.proposed_result is None:
			binding = current_binding()
			assert binding is not None
			if state.result_submissions >= binding.contract.policy.max_result_submissions:
				raise TaskConflictError(
					TaskErrorCode.SUBMISSION_LIMIT, "Result submission retry limit exceeded. Last rejection: " + error
				)
		return await reconciliation_finished() or (state is not None and state.proposed_result is not None)

	def budget_error(self, message: str) -> ValueError:
		return InvalidTaskError(TaskErrorCode.REQUIRED_INPUT_OVERFLOW, message)

	def context_error(self, message: str) -> ValueError:
		return InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, message)

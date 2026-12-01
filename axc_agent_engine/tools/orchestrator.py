"""Coordinate tool execution.
工具执行编排器。

把工具调用划分为批次：连续只读工具并发执行，写工具串行执行。
每次调用流程：pre_hooks → execute → post_hooks。

ToolOutput.context_view() 负责上下文安全序列化。"""

import asyncio
import math
from copy import deepcopy
from typing import Any

from pydantic import ValidationError

from axc_agent_engine.core.context import ExecutionContext
from axc_agent_engine.core.errors import ErrorCategory, ErrorEnvelope
from axc_agent_engine.core.plugin_manager import PluginManager
from axc_agent_engine.observability.audit import AuditEvent, AuditEventType
from axc_agent_engine.tasks.binding import current_binding
from axc_agent_engine.tasks.errors import CorrectableTaskError
from axc_agent_engine.tools.audit import audit_runtime
from axc_agent_engine.tools.batches import partition_tool_calls
from axc_agent_engine.tools.executor import SingleToolExecutor, ToolResult
from axc_agent_engine.tools.policy import evaluate_tool_policy
from axc_agent_engine.tools.registry import ToolRegistry
from axc_agent_engine.tools.runtime import (
	FilePreviewError,
	ToolCallRuntime,
	pop_current_tool_runtime,
	push_current_tool_runtime,
	step_timeout,
	tool_context,
	tool_runtime,
)


class ToolExecutionPipeline:
	def __init__(self, registry: ToolRegistry, plugin_manager: PluginManager, ctx: ExecutionContext) -> None:
		self.registry = registry
		self.plugin_manager = plugin_manager
		self.ctx = ctx

	async def execute(self, tool_calls: list[dict]) -> list[ToolResult]:
		self.ctx.check_cancelled()
		batches = partition_tool_calls(tool_calls, self.registry, self.ctx.config.tool_concurrency)
		results: list[ToolResult] = []
		for batch in batches:
			self.ctx.check_cancelled()
			if batch["concurrent"] and len(batch["calls"]) > 1:
				tasks = [asyncio.create_task(self.execute_single(tc)) for tc in batch["calls"]]
				try:
					results.extend(await asyncio.gather(*tasks))
				finally:
					for task in tasks:
						task.cancel()
					await asyncio.gather(*tasks, return_exceptions=True)
			else:
				for tc in batch["calls"]:
					self.ctx.check_cancelled()
					result = await self.execute_single(tc)
					results.append(result)
					tool = self.registry.get(result.tool_name)
					if result.success and tool is not None and tool.ends_run:
						return results
		return results

	async def execute_single(self, tc: dict) -> ToolResult:
		async with self.ctx.tool_slots:
			self.ctx.check_cancelled()
			return await _execute_single_with_timeout(tc, self.registry, self.plugin_manager, self.ctx)


async def execute_tool_calls(
	tool_calls: list[dict],
	registry: ToolRegistry,
	plugins: list[Any] | PluginManager,
	ctx: ExecutionContext,
) -> list[ToolResult]:
	"""Execute tool calls according to the orchestration policy. 按编排策略执行工具调用。"""
	plugin_manager = plugins if isinstance(plugins, PluginManager) else PluginManager(plugins)
	return await ToolExecutionPipeline(registry, plugin_manager, ctx).execute(tool_calls)


async def _execute_single_with_timeout(
	tc: dict, registry: ToolRegistry, plugin_manager: PluginManager, ctx: ExecutionContext
) -> ToolResult:
	"""Bound the complete invocation including hooks. 约束包含 hook 的完整调用期限。"""
	runtime = tool_runtime(tc, ctx, registry)
	invocation = _ToolInvocation(runtime, plugin_manager, ctx)
	timeout = _effective_orchestration_timeout(ctx, runtime)
	if timeout <= 0:
		return await invocation.run()
	deadline = asyncio.timeout(timeout)
	try:
		async with deadline:
			return await asyncio.create_task(invocation.run())
	except TimeoutError:
		if not deadline.expired():
			raise
		return await invocation.fail(
			ErrorEnvelope(
				code="tool.call_timeout",
				message=f"Tool call timeout ({timeout}s)",
				category=ErrorCategory.TIMEOUT,
				retryable=True,
				details={"tool_name": runtime.name, "timeout": timeout},
			)
		)


class _ToolInvocation:
	def __init__(self, runtime: ToolCallRuntime, plugins: PluginManager, ctx: ExecutionContext) -> None:
		self.runtime, self.plugins, self.ctx = runtime, plugins, ctx
		self.binding = current_binding()
		self.effect_id = ""
		self.read_started = False

	async def run(self) -> ToolResult:
		key = push_current_tool_runtime(self.ctx, self.runtime)
		try:
			self.ctx.check_cancelled()
			if self.runtime.argument_error:
				if self.binding is not None:
					await self.binding.guard()
				if self.runtime.tool_def is not None and self.runtime.tool_def.on_call is not None:
					await self.runtime.tool_def.on_call(self.runtime.arguments)
				return await self.fail(
					ErrorEnvelope(
						code="tool.invalid_arguments",
						message=self.runtime.argument_error,
						category=ErrorCategory.CONTRACT,
					)
				)
			if failure := await self._authorize():
				return failure
			await audit_runtime(
				self.ctx,
				self.runtime,
				AuditEvent(
					type=AuditEventType.TOOL_CALL_STARTED, metadata={"arguments_keys": sorted(self.runtime.arguments)}
				),
			)
			if self.binding is not None:
				await self.binding.guard()
			return await self._execute()
		finally:
			pop_current_tool_runtime(self.ctx, key)

	async def _authorize(self) -> ToolResult | None:
		runtime = self.runtime
		try:
			decision = await self.plugins.apply_pre_tool_call(self.ctx, runtime.name, runtime.arguments)
		except (FilePreviewError, CorrectableTaskError, ValidationError) as exc:
			return await self.fail(
				ErrorEnvelope(code="tool.execution_failed", message=str(exc), category=ErrorCategory.TOOL)
			)
		runtime.arguments = decision.arguments
		if not decision.allowed:
			reason = decision.reason or "工具调用被插件拒绝，但插件未提供具体原因"
			plugin_name = decision.plugin_name or "unknown"
			error = ErrorEnvelope(
				code=decision.code or "tool.rejected_by_plugin",
				category=ErrorCategory.POLICY,
				message=f"工具调用被插件 {plugin_name} 拒绝: {reason}",
				details={
					"tool_name": runtime.name,
					"plugin_name": plugin_name,
					"reason": reason,
					**(decision.details or {}),
				},
			)
		elif not runtime.tool_def:
			error = ErrorEnvelope(
				code="tool.unknown",
				message=f"Unknown tool: {runtime.name}",
				category=ErrorCategory.TOOL,
				details={"tool_name": runtime.name},
			)
		else:
			policy = evaluate_tool_policy(self.ctx, runtime)
			if policy.allowed:
				return None
			error = policy.to_error()
		return await self.fail(error, AuditEventType.TOOL_CALL_REJECTED)

	async def _before_execute(self) -> None:
		runtime, ctx = self.runtime, self.ctx
		assert runtime.tool_def is not None
		if runtime.tool_def.is_read_only:
			if self.binding is not None:
				binding = self.binding
				from axc_agent_engine.tasks.observations import start_read

				await self.binding.service.store.transact(
					self.binding.lease.scope_id,
					lambda tx: start_read(tx, binding, (runtime.tool_call_id, runtime.name, runtime.arguments)),
				)
				self.read_started = True
			return
		if not runtime.tool_def.tracks_effects:
			return
		if self.binding is not None:
			self.effect_id = await self.binding.begin_write(runtime.name, runtime.arguments)
		if ctx.runtime.before_write:
			await ctx.runtime.before_write(runtime.tool_call_id, runtime.name, ctx.state.metadata.get("por_step_id"))

	async def _execute(self) -> ToolResult:
		runtime = self.runtime
		assert runtime.tool_def is not None
		if runtime.approved_arguments is not None and runtime.arguments != runtime.approved_arguments:
			return await self.fail(
				ErrorEnvelope(
					code="tool.approval_changed", message="审批后的工具参数已被修改", category=ErrorCategory.POLICY
				)
			)
		try:
			result = await SingleToolExecutor().execute(
				runtime.tool_def,
				runtime.arguments,
				runtime.tool_call_id,
				tool_context(self.ctx, runtime),
				before_execute=self._before_execute,
			)
		except asyncio.CancelledError:
			self.ctx.cancel("cancelled")
			raise
		return await self._finish(result)

	async def _record_read(self, result: ToolResult) -> None:
		from axc_agent_engine.tasks.observations import finish_read

		binding = self.binding
		assert binding is not None
		output = result.output.to_dict() if result.output is not None else None
		summary = (result.output.summary or result.output.context_view()) if result.output is not None else result.error

		def persist(tx):
			observation = finish_read(tx, binding, self.runtime.tool_call_id, (result.success, output, summary))
			return observation, tx.task(binding.lease.task_id).state_version

		observation, version = await binding.service.store.transact(binding.lease.scope_id, persist)
		if result.output is not None and observation.blocked_versions:
			from axc_agent_engine.tasks.schema import content_hash

			receipt = {
				"tool_call_id": observation.tool_call_id,
				"tool_name": observation.tool_name,
				"success": observation.success,
				"started_at": observation.started_at,
				"result_hash": content_hash(output),
				"summary": summary,
			}
			if binding.reconciliation_run_id:
				receipt["task_id"] = binding.lease.task_id
				receipt["state_version"] = version
			result.output.context_records[f"read:{self.runtime.tool_call_id}"] = receipt

	async def _finish(self, result: ToolResult) -> ToolResult:
		runtime, ctx = self.runtime, self.ctx
		assert runtime.tool_def is not None
		if self.read_started:
			await self._record_read(result)
		if result.output is not None:
			if self.binding is not None and self.effect_id:
				await self.binding.finish_write(self.effect_id, result.success, result.output.to_dict())
			if ctx.runtime.after_write and not runtime.tool_def.is_read_only and runtime.tool_def.tracks_effects:
				ctx.runtime.after_write(runtime.tool_call_id)
			ctx.check_cancelled()
			from axc_agent_engine.tasks.tool_context import remember_tool_context

			remember_tool_context(ctx, runtime.name, result.output.context_records)
			required = deepcopy(result.output.context_records)
			result.output = await self.plugins.apply_post_tool_call(
				ctx,
				runtime.name,
				runtime.arguments,
				result.output,
				result.duration_ms,
			)
			if result.output.context_records != required:
				raise ValueError("A post-tool hook changed required context records")
		if result.success:
			await audit_runtime(
				ctx, runtime, AuditEvent(type=AuditEventType.TOOL_CALL_COMPLETED, duration_ms=result.duration_ms)
			)
			return result
		return await self.fail(
			ErrorEnvelope(
				code="tool.execution_failed",
				message=result.error,
				category=ErrorCategory.TOOL,
				details={"tool_name": runtime.name},
			),
			duration_ms=result.duration_ms,
		)

	async def fail(
		self, error: ErrorEnvelope, audit_type: AuditEventType = AuditEventType.TOOL_CALL_FAILED, duration_ms: int = 0
	) -> ToolResult:
		runtime, ctx = self.runtime, self.ctx
		await audit_runtime(
			ctx, runtime, AuditEvent(type=audit_type, allowed=False, duration_ms=duration_ms, error=error.to_dict())
		)
		if self.plugins.plugins:
			key = push_current_tool_runtime(ctx, runtime)
			try:
				await self.plugins.on_tool_call_failed(
					ctx, runtime.name, runtime.arguments, error.to_dict(), duration_ms
				)
			finally:
				pop_current_tool_runtime(ctx, key)
		return ToolResult(
			tool_call_id=runtime.tool_call_id,
			tool_name=runtime.name,
			arguments=runtime.arguments,
			error=error.message,
			success=False,
		)


def _effective_orchestration_timeout(ctx: ExecutionContext, runtime: ToolCallRuntime) -> float:
	timeout = step_timeout(ctx)
	tool = runtime.tool_def
	if tool is None or tool.orchestration_timeout is None or runtime.argument_error:
		return timeout
	requested = tool.orchestration_timeout(runtime.arguments)
	if not math.isfinite(requested) or requested < 0:
		raise ValueError("Tool orchestration timeout must be finite and nonnegative")
	return max(timeout, requested)

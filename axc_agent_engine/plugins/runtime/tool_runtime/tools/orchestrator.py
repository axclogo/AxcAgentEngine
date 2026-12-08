"""Run hooked calls: parallel reads, serial writes, safe context. 编排 hook 调用：并行读、串行写、安全上下文。"""

import asyncio
import math
from copy import deepcopy

from pydantic import ValidationError

from axc_agent_engine.extensions.agent_ports import HookManagerPort
from axc_agent_engine.extensions.audit import AuditEvent, AuditEventType
from axc_agent_engine.extensions.errors import ErrorCategory, ErrorEnvelope
from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.execution_hooks import CorrectableToolError, current_execution_hooks
from axc_agent_engine.extensions.runtime_ports import ToolRegistryPort
from axc_agent_engine.extensions.tool_call import ToolCallRuntime
from axc_agent_engine.extensions.tool_result import ToolResult
from axc_agent_engine.plugin_support.receipts import remember_receipts
from axc_agent_engine.plugin_support.streams import cancel_all_and_wait
from axc_agent_engine.plugins.runtime.tool_runtime.tools.audit import audit_runtime
from axc_agent_engine.plugins.runtime.tool_runtime.tools.batches import partition_tool_calls
from axc_agent_engine.plugins.runtime.tool_runtime.tools.executor import SingleToolExecutor
from axc_agent_engine.plugins.runtime.tool_runtime.tools.policy import evaluate_tool_policy
from axc_agent_engine.plugins.runtime.tool_runtime.tools.runtime import (
	FilePreviewError,
	pop_current_tool_runtime,
	push_current_tool_runtime,
	step_timeout,
	tool_context,
	tool_runtime,
)


class ToolExecutionPipeline:
	def __init__(self, registry: ToolRegistryPort, plugin_manager: HookManagerPort, ctx: ExecutionContext) -> None:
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
					await cancel_all_and_wait(tasks)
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
		tool = self.registry.get(tc.get("name", ""))
		# Coordinators borrow no leaf slot; nested calls share the run limit. 编排器不占叶子槽，子调用共享运行上限。
		if tool is not None and tool.orchestrates_tools:
			return await _execute_single_with_timeout(tc, self.registry, self.plugin_manager, self.ctx)
		async with self.ctx.tool_slots:
			self.ctx.check_cancelled()
			return await _execute_single_with_timeout(tc, self.registry, self.plugin_manager, self.ctx)


async def execute_tool_calls(
	tool_calls: list[dict],
	registry: ToolRegistryPort,
	plugins: HookManagerPort,
	ctx: ExecutionContext,
) -> list[ToolResult]:
	"""Execute tool calls according to the orchestration policy. 按编排策略执行工具调用。"""
	return await ToolExecutionPipeline(registry, plugins, ctx).execute(tool_calls)


async def _execute_single_with_timeout(
	tc: dict, registry: ToolRegistryPort, plugin_manager: HookManagerPort, ctx: ExecutionContext
) -> ToolResult:
	"""Bound the complete invocation including hooks. 约束包含 hook 的完整调用期限。"""
	runtime = tool_runtime(tc, ctx, registry)
	invocation = _ToolInvocation(runtime, plugin_manager, ctx)
	try:
		timeout = _effective_orchestration_timeout(ctx, runtime)
	except (CorrectableToolError, ValidationError) as exc:
		runtime.argument_error = str(exc)
		timeout = step_timeout(ctx)
	if timeout <= 0:
		return await invocation.run()
	deadline = asyncio.timeout(timeout)
	async with deadline:
		try:
			result = await asyncio.create_task(invocation.run())
		except asyncio.CancelledError:
			if not deadline.expired():
				raise
	if deadline.expired():
		return await invocation.fail(
			ErrorEnvelope(
				code="tool.call_timeout",
				message=f"Tool call timeout ({timeout}s)",
				category=ErrorCategory.TIMEOUT,
				retryable=True,
				details={"tool_name": runtime.name, "timeout": timeout},
			)
		)
	return result


class _ToolInvocation:
	def __init__(self, runtime: ToolCallRuntime, plugins: HookManagerPort, ctx: ExecutionContext) -> None:
		self.runtime, self.plugins, self.ctx = runtime, plugins, ctx
		self.extension = current_execution_hooks().tool_invocation(runtime, ctx)

	async def run(self) -> ToolResult:
		key = push_current_tool_runtime(self.ctx, self.runtime)
		try:
			self.ctx.check_cancelled()
			if self.runtime.argument_error:
				await self.extension.guard()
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
			await self.extension.guard()
			return await self._execute()
		finally:
			pop_current_tool_runtime(self.ctx, key)

	async def _authorize(self) -> ToolResult | None:
		runtime = self.runtime
		try:
			decision = await self.plugins.apply_pre_tool_call(self.ctx, runtime.name, runtime.arguments)
		except (FilePreviewError, CorrectableToolError, ValidationError) as exc:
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
		await self.extension.before()
		if runtime.tool_def.is_read_only or not runtime.tool_def.tracks_effects:
			return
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
		result = await SingleToolExecutor().execute(
			runtime.tool_def,
			runtime.arguments,
			runtime.tool_call_id,
			tool_context(self.ctx, runtime),
			before_execute=self._before_execute,
		)
		return await self._finish(result)

	async def _finish(self, result: ToolResult) -> ToolResult:
		runtime, ctx = self.runtime, self.ctx
		assert runtime.tool_def is not None
		await self.extension.after(result)
		if result.output is not None:
			if ctx.runtime.after_write and not runtime.tool_def.is_read_only and runtime.tool_def.tracks_effects:
				ctx.runtime.after_write(runtime.tool_call_id)
			ctx.check_cancelled()
			output_error = result.output.is_error and result.error == result.output._content_as_str()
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
			remember_receipts(ctx, runtime.name, required)
			if output_error:
				result.error = result.output._content_as_str()
		if result.success:
			await audit_runtime(
				ctx, runtime, AuditEvent(type=AuditEventType.TOOL_CALL_COMPLETED, duration_ms=result.duration_ms)
			)
			return result
		if not result.error_code:
			result.error_code = (
				result.output.metadata.get("error_code", "tool.execution_failed")
				if result.output
				else "tool.execution_failed"
			)
		await self.fail(
			ErrorEnvelope(
				code=result.error_code,
				message=result.error,
				category=ErrorCategory.TOOL,
				details={"tool_name": runtime.name},
			),
			duration_ms=result.duration_ms,
		)
		return result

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
			error_code=error.code,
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

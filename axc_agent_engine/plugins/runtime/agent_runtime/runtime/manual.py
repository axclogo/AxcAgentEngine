"""Run human-initiated tools through the shared execution pipeline. 通过共享执行管线运行人工发起的工具。"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from copy import deepcopy
from dataclasses import dataclass, replace
from sys import exception
from uuid import uuid4

from axc_agent_engine.extensions.agent_ports import HookManagerPort
from axc_agent_engine.extensions.errors import (
	ExecutionCancelledError,
	ExecutionTimeoutError,
	InvalidArgumentError,
	NotFoundError,
)
from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.run_control import RunControlPort
from axc_agent_engine.extensions.run_request import require_identifier
from axc_agent_engine.extensions.runtime_ports import ToolRegistryPort
from axc_agent_engine.extensions.runtime_services import TOOL_EXECUTOR
from axc_agent_engine.extensions.tool_call import ToolCallError, ToolCallOptions, ToolCallResult
from axc_agent_engine.extensions.tool_result import ToolResult
from axc_agent_engine.plugins.runtime.agent_runtime.runtime.lifecycle import finish_cleanup


@dataclass(frozen=True)
class ManualToolExecution:
	"""Bound collaborators for one manual call. 单次手动调用的绑定协作者。"""

	registry: ToolRegistryPort
	plugins: HookManagerPort
	ctx: ExecutionContext
	options: ToolCallOptions | None
	run_control: RunControlPort
	admit: Callable[[str], AbstractAsyncContextManager[None]]


async def execute_manual_tool(name: str, arguments: dict, execution: ManualToolExecution) -> ToolCallResult:
	"""Execute one stoppable human call without constructing a model turn. 执行一次可停止的人工调用，不构造模型轮次。"""
	options = _validated_options(execution.options)
	require_identifier(name, "tool name")
	if not isinstance(arguments, dict):
		raise InvalidArgumentError("Tool arguments must be a dictionary")
	name = execution.registry.resolve_name(name)
	arguments = deepcopy(arguments)
	run_id = options.run_id or uuid4().hex
	metadata = deepcopy(options.metadata)
	session_id = metadata.get("session_id", run_id)
	if not isinstance(session_id, str) or not session_id.strip():
		raise InvalidArgumentError("session_id must be a nonempty string")
	require_identifier(session_id, "session_id")
	metadata["session_id"] = session_id
	options = replace(options, run_id=run_id, metadata=metadata)
	execution.ctx.state.metadata.update(metadata)
	execution.ctx.state.metadata.update(run_id=run_id, actor="human", invocation_initiator="human")
	execution.ctx.runtime.interaction_channel = options.interaction_channel
	return await _registered_call(execution, name, arguments, run_id, session_id)


async def _registered_call(
	execution: ManualToolExecution, name: str, arguments: dict, run_id: str, session_id: str
) -> ToolCallResult:
	with execution.run_control.claim(run_id):
		call_id = uuid4().hex
		started = time.monotonic()
		task = asyncio.create_task(_execute_registered(execution, name, arguments, run_id, call_id))
		token = execution.run_control.register(run_id, execution.ctx, task)

		def finished(done: asyncio.Task) -> None:
			execution.run_control.unregister(run_id, execution.ctx, done)
			if not done.cancelled():
				done.exception()

		task.add_done_callback(finished)
		cancel_wait = asyncio.create_task(token.cancelled_event.wait())
		try:
			done, _ = await asyncio.wait({task, cancel_wait}, return_when=asyncio.FIRST_COMPLETED)
			if task in done:
				if task.cancelled():
					return _cancelled_result(
						run_id, {"id": call_id, "name": name, "arguments": arguments}, token.reason, started
					)
				return task.result()
			try:
				return await _await_cancelled(task)
			except asyncio.CancelledError:
				return _cancelled_result(
					run_id, {"id": call_id, "name": name, "arguments": arguments}, token.reason, started
				)
		except asyncio.CancelledError:
			token.cancel(execution.ctx.state.cancel_reason or "cancelled")
			await _await_cancelled(task)
			raise
		finally:
			cancel_wait.cancel()


async def _execute_registered(
	execution: ManualToolExecution, name: str, arguments: dict, run_id: str, call_id: str
) -> ToolCallResult:
	session_id = execution.ctx.state.metadata["session_id"]
	channel = execution.options.interaction_channel if execution.options else None
	bound = cancelled = False
	cancel_reason = end_result = ""
	started = time.monotonic()
	try:
		if channel is not None:
			channel._bind_run(run_id)
			bound = True
		async with execution.admit(session_id):
			result, end_result, cancel_reason = await _execute_admitted(execution, name, arguments, call_id)
		return _call_result(result, run_id, started)
	except (asyncio.CancelledError, ExecutionCancelledError) as exc:
		token = execution.run_control.token(run_id)
		if token is None or not token.cancelled:
			raise
		cancelled = True
		cancel_reason = str(exc) or execution.ctx.state.cancel_reason or token.reason
		execution.ctx.cancel(cancel_reason)
		return _cancelled_result(run_id, {"id": call_id, "name": name, "arguments": arguments}, cancel_reason, started)
	finally:
		original = exception()
		if original is not None and not cancel_reason:
			cancel_reason = str(original) or type(original).__name__
		try:
			await finish_cleanup(execution.plugins.on_execution_end(execution.ctx, end_result, cancel_reason), original)
		finally:
			if bound:
				assert channel is not None
				channel._close_run("run_cancelled" if cancelled else "run_finished")


async def _execute_admitted(
	execution: ManualToolExecution, name: str, arguments: dict, call_id: str
) -> tuple[ToolResult, str, str]:
	await execution.plugins.on_execution_start(execution.ctx)
	if not execution.registry.has(name):
		raise NotFoundError(f"Tool not found: {name}")
	results = await execution.ctx.services.require(TOOL_EXECUTOR)(
		[{"id": call_id, "name": name, "arguments": arguments}],
		execution.registry,
		execution.plugins,
		execution.ctx,
	)
	if len(results) != 1:
		raise RuntimeError("Manual tool execution must return exactly one result")
	result = results[0]
	cancel_reason = "" if result.success else result.error or result.error_code or "tool_call_failed"
	return result, result.context_view(), cancel_reason


async def _await_cancelled(task: asyncio.Task) -> ToolCallResult:
	try:
		return await asyncio.wait_for(asyncio.shield(task), 4)
	except TimeoutError:
		task.cancel()
		try:
			return await asyncio.wait_for(asyncio.shield(task), 1)
		except TimeoutError as exc:
			raise ExecutionTimeoutError("Manual tool call did not stop within 5 seconds") from exc


def _validated_options(options: ToolCallOptions | None) -> ToolCallOptions:
	if options is None:
		return ToolCallOptions()
	if not isinstance(options, ToolCallOptions):
		raise InvalidArgumentError("options must be ToolCallOptions or None")
	return options


def _call_result(result: ToolResult, run_id: str, started: float) -> ToolCallResult:
	output = result.output
	error = None
	if not result.success:
		if not result.error_code or not result.error:
			raise RuntimeError("Failed manual tool results require an error code and reason")
		error = ToolCallError(result.error_code, result.error)
	return ToolCallResult(
		run_id=run_id,
		tool_call_id=result.tool_call_id,
		tool_name=result.tool_name,
		arguments=result.arguments,
		success=result.success,
		content=output.content if output else None,
		error=error,
		duration_ms=int((time.monotonic() - started) * 1000),
		artifacts=list(output.artifacts) if output else [],
	)


def _cancelled_result(run_id: str, call: dict, reason: str, started: float) -> ToolCallResult:
	return ToolCallResult(
		run_id=run_id,
		tool_call_id=call["id"],
		tool_name=call["name"],
		arguments=call["arguments"],
		success=False,
		content=None,
		error=ToolCallError("tool.call_cancelled", reason),
		duration_ms=int((time.monotonic() - started) * 1000),
		artifacts=[],
	)

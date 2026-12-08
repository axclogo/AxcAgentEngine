"""Validate and time one tool call; retry read-only tools. 校验单次工具调用并计时，仅重试只读工具。"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import replace
from typing import Any

from pydantic import ValidationError

from axc_agent_engine.extensions.execution_hooks import CorrectableToolError, ExecutionAuthorityError
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_context import ToolContext
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.extensions.tool_result import ToolExecutionTimeout, ToolResult
from axc_agent_engine.plugins.runtime.tool_runtime.tools.validation import ToolArgumentValidator

logger = logging.getLogger(__name__)

_RETRYABLE_KEYWORDS = [
	"timeout",
	"timed out",
	"connection",
	"connect",
	"network",
	"socket",
	"reset",
	"refused",
	"unavailable",
	"502",
	"503",
	"504",
	"429",
	"too many requests",
	"rate limit",
	"temporary",
	"transient",
	"retry",
]

_NON_RETRYABLE_KEYWORDS = [
	"permission",
	"forbidden",
	"403",
	"401",
	"unauthorized",
	"invalid",
	"missing",
	"not found",
	"404",
	"bad request",
	"400",
	"validation",
	"parameter",
	"argument",
]


class ToolRetryPolicy:
	def max_retries(self, tool_def: ToolDefinition) -> int:
		return 2 if tool_def.is_read_only else 0

	def should_retry(self, error: str) -> bool:
		return is_retryable_error(error)

	def delay(self, attempt: int) -> float:
		return 1.0 * (attempt + 1)


class SingleToolExecutor:
	def __init__(
		self,
		validator: ToolArgumentValidator | None = None,
		retry_policy: ToolRetryPolicy | None = None,
	) -> None:
		self.validator = ToolArgumentValidator() if validator is None else validator
		self.retry_policy = ToolRetryPolicy() if retry_policy is None else retry_policy

	async def execute(
		self,
		tool_def: ToolDefinition,
		arguments: dict[str, Any],
		tool_call_id: str = "",
		context: "ToolContext | dict[str, Any] | None" = None,
		*,
		before_execute: Callable[[], Awaitable[None]] | None = None,
	) -> ToolResult:
		if tool_def.execute is None:
			return ToolResult(
				tool_call_id=tool_call_id,
				tool_name=tool_def.name,
				arguments=deepcopy(arguments),
				error="Tool has no execute function",
				success=False,
				error_code="tool.execution_failed",
			)
		if tool_def.on_call is not None:
			await tool_def.on_call(deepcopy(arguments))
		validation_error = await self._validate_arguments(tool_def, arguments)
		if validation_error:
			return ToolResult(
				tool_call_id=tool_call_id,
				tool_name=tool_def.name,
				arguments=deepcopy(arguments),
				error=validation_error,
				success=False,
				error_code="tool.invalid_arguments",
			)
		max_retries = self.retry_policy.max_retries(tool_def)
		result: ToolResult | None = None
		ctx_dict: dict[str, Any] = {}
		if context is not None:
			ctx_dict = context.to_dict() if isinstance(context, ToolContext) else context
		if before_execute is not None:
			await before_execute()
		for attempt in range(max_retries + 1):
			result = await _execute_once(tool_def, arguments, tool_call_id, ctx_dict)
			if result.success:
				return result
			if attempt < max_retries and self.retry_policy.should_retry(result.error):
				logger.info(f"Tool {tool_def.name} retry #{attempt + 1} (error: {result.error})")
				await asyncio.sleep(self.retry_policy.delay(attempt))
				continue
			break
		return result  # type: ignore[return-value]

	async def _validate_arguments(self, tool_def: ToolDefinition, arguments: dict[str, Any]) -> str | None:
		if error := self.validator.validate(tool_def, arguments):
			return error
		if tool_def.validate_arguments is not None:
			try:
				await tool_def.validate_arguments(deepcopy(arguments))
			except ExecutionAuthorityError:
				raise
			except ValueError as exc:
				return str(exc)
		return None


def is_retryable_error(error_str: str) -> bool:
	"""Decide whether an error is retryable. 判断错误是否可重试。"""
	lower = error_str.lower()
	for kw in _NON_RETRYABLE_KEYWORDS:
		if kw in lower:
			return False
	for kw in _RETRYABLE_KEYWORDS:
		if kw in lower:
			return True
	return False


async def execute_tool(
	tool_def: ToolDefinition,
	arguments: dict[str, Any],
	tool_call_id: str = "",
	context: "ToolContext | dict[str, Any] | None" = None,
) -> ToolResult:
	"""Execute one tool call with validation and automatic retry for read-only tools. 执行单个工具调用，包含参数校验和自动重试。"""
	return await SingleToolExecutor().execute(tool_def, arguments, tool_call_id, context)


def _timeout_result(result: ToolResult, tool_def: ToolDefinition, started: float) -> ToolResult:
	return replace(
		result,
		error=f"Tool execution timeout ({tool_def.timeout}s)",
		success=False,
		duration_ms=int((time.time() - started) * 1000),
		error_code="tool.call_timeout",
	)


async def _execute_once(
	tool_def: ToolDefinition,
	arguments: dict[str, Any],
	tool_call_id: str = "",
	context: dict[str, Any] | None = None,
) -> ToolResult:
	"""Execute one attempt and require a structured tool output. 执行一次工具调用尝试，并强制返回 ToolOutput。"""
	start = time.time()
	result = ToolResult(tool_call_id=tool_call_id, tool_name=tool_def.name, arguments=arguments)
	try:
		raw_result, expired = await _await_tool_execute(tool_def, arguments, context or {})
		duration_ms = int((time.time() - start) * 1000)
	except asyncio.CancelledError:
		raise
	except ToolExecutionTimeout:
		return _timeout_result(result, tool_def, start)
	except (CorrectableToolError, ValidationError) as e:
		logger.exception(f"Tool execution failed: {tool_def.name}")
		return replace(
			result,
			error=str(e),
			success=False,
			duration_ms=int((time.time() - start) * 1000),
			error_code="tool.execution_failed",
		)
	# English: ToolOutput is a hard plugin contract. 中文：ToolOutput 是插件必须遵守的硬边界。
	if not isinstance(raw_result, ToolOutput):
		raise TypeError(f"工具必须返回 ToolOutput，实际得到 {type(raw_result).__name__}")
	if expired:
		return replace(_timeout_result(result, tool_def, start), output=raw_result)
	if raw_result.is_error:
		return replace(
			result,
			output=raw_result,
			error=raw_result._content_as_str(),
			success=False,
			duration_ms=duration_ms,
			error_code=raw_result.metadata.get("error_code", "tool.execution_failed"),
		)
	return replace(result, output=raw_result, success=True, duration_ms=duration_ms)


async def _await_tool_execute(
	tool_def: ToolDefinition, arguments: dict[str, Any], context: dict[str, Any]
) -> tuple[Any, bool]:
	assert tool_def.execute is not None
	timeout = tool_def.timeout
	if timeout is None or timeout <= 0:
		return await tool_def.execute(arguments, context), False
	deadline = asyncio.timeout(timeout)
	async with deadline:
		try:
			output = await tool_def.execute(arguments, context)
		except asyncio.CancelledError as exc:
			if not deadline.expired():
				raise
			raise ToolExecutionTimeout from exc
	return output, deadline.expired()

"""Executes one tool call with argument validation, timeout handling, and
read-only retry behavior.
工具执行器 — 单个工具调用的重试与校验。"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass, replace
from typing import Any

from pydantic import ValidationError

from axc_agent_engine.core.schema import ToolDefinition
from axc_agent_engine.tasks.errors import CorrectableTaskError, TaskError
from axc_agent_engine.tools.context import ToolContext
from axc_agent_engine.tools.tool_output import ToolOutput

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


@dataclass
class ToolResult:
	"""Normalized result of one tool execution.
	工具执行结果。"""

	tool_call_id: str
	tool_name: str
	arguments: dict[str, Any]
	output: ToolOutput | None = None
	error: str = ""
	success: bool = True
	duration_ms: int = 0

	def __post_init__(self) -> None:
		self.arguments = deepcopy(self.arguments)
		if self.output is not None:
			self.output = ToolOutput.from_dict(self.output.to_dict())

	def context_view(self) -> str:
		"""English: Return the LLM context view. 中文：返回写入 LLM 上下文的视图。"""
		if self.output is None:
			return ""
		return self.output.context_view()


class ToolExecutionTimeout(TimeoutError):
	"""The configured tool deadline expired. 配置的工具执行期限已到。"""


class ToolArgumentValidator:
	def validate(self, tool_def: ToolDefinition, arguments: dict[str, Any]) -> str | None:
		schema = tool_def.parameters
		if not schema or schema.get("type") != "object":
			return None
		required = schema.get("required", [])
		properties = schema.get("properties", {})
		for field_name in required:
			if field_name not in arguments:
				return f"Missing required parameter: {field_name}"
		for key, value in arguments.items():
			if key not in properties:
				continue
			error = self._validate_property(key, value, properties[key])
			if error:
				return error
		return None

	def _validate_property(self, key: str, value: Any, prop_schema: dict[str, Any]) -> str | None:
		expected_type = prop_schema.get("type")
		if expected_type and not _type_matches(value, expected_type):
			return f"Parameter '{key}' type mismatch: expected {expected_type}, got {type(value).__name__}"
		enum_values = prop_schema.get("enum")
		if enum_values is not None and value not in enum_values:
			return f"Parameter '{key}' must be one of {enum_values}, got {value!r}"
		if isinstance(value, str):
			min_len = prop_schema.get("minLength")
			max_len = prop_schema.get("maxLength")
			if min_len is not None and len(value) < min_len:
				return f"Parameter '{key}' too short: minimum {min_len} chars"
			if max_len is not None and len(value) > max_len:
				return f"Parameter '{key}' too long: maximum {max_len} chars"
		if isinstance(value, (int, float)) and not isinstance(value, bool):
			minimum = prop_schema.get("minimum")
			maximum = prop_schema.get("maximum")
			if minimum is not None and value < minimum:
				return f"Parameter '{key}' below minimum: {minimum}"
			if maximum is not None and value > maximum:
				return f"Parameter '{key}' above maximum: {maximum}"
		return None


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
		if not tool_def.execute:
			return ToolResult(
				tool_call_id=tool_call_id,
				tool_name=tool_def.name,
				arguments=deepcopy(arguments),
				error="Tool has no execute function",
				success=False,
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
			)
		max_retries = self.retry_policy.max_retries(tool_def)
		result: ToolResult | None = None
		ctx_dict: dict[str, Any] = {}
		if context is not None:
			ctx_dict = context.to_dict() if isinstance(context, ToolContext) else context
		if before_execute:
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
			except TaskError:
				raise
			except ValueError as exc:
				return str(exc)
		return None


def is_retryable_error(error_str: str) -> bool:
	"""Decide whether an error is retryable.
	判断错误是否可重试。"""
	lower = error_str.lower()
	for kw in _NON_RETRYABLE_KEYWORDS:
		if kw in lower:
			return False
	for kw in _RETRYABLE_KEYWORDS:
		if kw in lower:
			return True
	return False


def _type_matches(value: Any, expected_type: str) -> bool:
	"""Check a value against its declared schema type.
	检查值是否匹配期望的 JSON Schema 类型。"""
	if value is None:
		return True
	if expected_type == "boolean":
		return isinstance(value, bool)
	if expected_type == "integer":
		return isinstance(value, int) and not isinstance(value, bool)
	type_map: dict[str, type | tuple[type, ...]] = {
		"string": str,
		"number": (int, float),
		"array": list,
		"object": dict,
	}
	expected = type_map.get(expected_type)
	if expected is None:
		return True
	return isinstance(value, expected)


async def execute_tool(
	tool_def: ToolDefinition,
	arguments: dict[str, Any],
	tool_call_id: str = "",
	context: "ToolContext | dict[str, Any] | None" = None,
) -> ToolResult:
	"""Execute one tool call with validation and automatic retry for read-only tools.
	执行单个工具调用，包含参数校验和自动重试。"""
	return await SingleToolExecutor().execute(tool_def, arguments, tool_call_id, context)


async def _execute_once(
	tool_def: ToolDefinition,
	arguments: dict[str, Any],
	tool_call_id: str = "",
	context: dict[str, Any] | None = None,
) -> ToolResult:
	"""Execute one attempt and require a structured tool output.
	执行一次工具调用尝试，并强制返回 ToolOutput。"""
	start = time.time()
	result = ToolResult(tool_call_id=tool_call_id, tool_name=tool_def.name, arguments=arguments)
	try:
		raw_result = await _await_tool_execute(tool_def, arguments, context or {})
		duration_ms = int((time.time() - start) * 1000)
	except asyncio.CancelledError:
		raise
	except TaskError:
		raise
	except ToolExecutionTimeout:
		return replace(
			result,
			error=f"Tool execution timeout ({tool_def.timeout}s)",
			success=False,
			duration_ms=int((time.time() - start) * 1000),
		)
	except (CorrectableTaskError, ValidationError) as e:
		logger.exception(f"Tool execution failed: {tool_def.name}")
		return replace(result, error=str(e), success=False, duration_ms=int((time.time() - start) * 1000))
	# English: ToolOutput is a hard plugin contract. 中文：ToolOutput 是插件必须遵守的硬边界。
	if not isinstance(raw_result, ToolOutput):
		raise TypeError(f"工具必须返回 ToolOutput，实际得到 {type(raw_result).__name__}")
	if raw_result.is_error:
		return replace(
			result, output=raw_result, error=raw_result._content_as_str(), success=False, duration_ms=duration_ms
		)
	return replace(result, output=raw_result, success=True, duration_ms=duration_ms)


async def _await_tool_execute(tool_def: ToolDefinition, arguments: dict[str, Any], context: dict[str, Any]) -> Any:
	assert tool_def.execute is not None
	timeout = tool_def.timeout
	if timeout is None or timeout <= 0:
		return await tool_def.execute(arguments, context)
	deadline = asyncio.timeout(timeout)
	try:
		async with deadline:
			return await tool_def.execute(arguments, context)
	except TimeoutError as exc:
		if not deadline.expired():
			raise
		raise ToolExecutionTimeout from exc

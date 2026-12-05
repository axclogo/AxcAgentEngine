"""Typed tool decorator requiring ToolOutput returns. 类型化工具装饰器；必须返回 ToolOutput。"""

import functools
import inspect
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any, get_type_hints

from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_output import ToolOutput

_PYTHON_TYPE_TO_JSON = {
	str: "string",
	int: "integer",
	float: "number",
	bool: "boolean",
	list: "array",
	dict: "object",
}


@dataclass(frozen=True)
class ToolOptions:
	"""Tool execution policy independent of its presentation. 工具执行策略独立于展示信息。"""

	is_read_only: bool = False
	timeout: int = 120
	deferred: bool = False


def tool(
	name: str = "", description: str = "", *, display_name: str = "", options: ToolOptions | None = None
) -> Callable:
	"""Build an async tool; reject non-ToolOutput return annotations. 从异步函数创建工具；拒绝其他返回类型标注。"""
	options = options if options is not None else ToolOptions()

	def decorator(fn: Callable[..., Coroutine]) -> Callable:
		tool_name = name or fn.__name__
		tool_desc = description or (fn.__doc__ or "").strip().split("\n")[0]
		parameters = _build_parameters_schema(fn)
		# Validate the return annotation. 校验返回类型标注
		hints = get_type_hints(fn)
		return_type = hints.get("return")
		if return_type is not None and return_type is not ToolOutput:
			raise TypeError(f"工具 '{tool_name}' 必须返回 ToolOutput，实际返回标注为：{return_type}")

		execute = _tool_executor(fn)

		tool_def = ToolDefinition(
			name=tool_name,
			display_name=display_name,
			description=tool_desc,
			parameters=parameters,
			execute=execute,
			is_read_only=options.is_read_only,
			timeout=options.timeout,
			deferred=options.deferred,
		)

		@functools.wraps(fn)
		async def wrapper(*a, **kw):
			return await fn(*a, **kw)

		wrapper.__dict__["tool_definition"] = tool_def
		return wrapper

	return decorator


def _build_parameters_schema(fn: Callable) -> dict[str, Any]:
	"""Derive parameter types from function annotations. 根据函数类型标注构建 JSON Schema。"""
	hints = get_type_hints(fn)
	sig = inspect.signature(fn)
	properties: dict[str, Any] = {}
	required: list[str] = []
	for param_name, param in sig.parameters.items():
		if param_name in ("args", "context", "self", "cls"):
			continue
		param_type = hints.get(param_name, str)
		json_type = _PYTHON_TYPE_TO_JSON.get(param_type, "string")
		prop: dict[str, Any] = {"type": json_type}
		properties[param_name] = prop
		if param.default is inspect.Parameter.empty:
			required.append(param_name)
		else:
			prop["default"] = param.default
	schema: dict[str, Any] = {"type": "object", "properties": properties}
	if required:
		schema["required"] = required
	return schema


def _tool_executor(fn: Callable) -> Callable:
	async def execute(args: dict, context: dict) -> ToolOutput:
		sig = inspect.signature(fn)
		bound_args = {}
		for param_name, param in sig.parameters.items():
			if param_name in ("args", "context"):
				continue
			if param_name in args:
				bound_args[param_name] = args[param_name]
			elif param.default is not inspect.Parameter.empty:
				bound_args[param_name] = param.default
		return await fn(**bound_args)

	return execute

"""Public data contracts and reference implementations. 公共数据契约与参考实现。"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from axc_agent_engine.extensions.errors import ExecutionTimeoutError
from axc_agent_engine.extensions.tool_output import ToolOutput


@dataclass
class ToolResult:
	"""Normalized result of one tool execution. 工具执行结果。"""

	tool_call_id: str
	tool_name: str
	arguments: dict[str, Any]
	output: ToolOutput | None = None
	error: str = ""
	success: bool = True
	duration_ms: int = 0
	error_code: str = ""

	def __post_init__(self) -> None:
		self.arguments = deepcopy(self.arguments)
		if self.output is not None:
			self.output = ToolOutput.from_dict(self.output.to_dict())

	def context_view(self) -> str:
		"""English: Return the LLM context view. 中文：返回写入 LLM 上下文的视图。"""
		if self.output is None:
			return ""
		return self.output.context_view()


class ToolExecutionTimeout(ExecutionTimeoutError, TimeoutError):
	"""The configured tool deadline expired. 配置的工具执行期限已到。"""

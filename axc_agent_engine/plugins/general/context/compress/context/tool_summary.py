"""LLM-backed tool-use summaries for compressed context. 由模型生成压缩上下文中的工具调用摘要。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from axc_agent_engine.extensions.model_calls import auxiliary_text
from axc_agent_engine.extensions.tool_output import ToolOutput

TOOL_SUMMARY_PROMPT = """请总结下面的工具活动，供后续上下文使用。

保留长期有效的事实、文件路径、ID、错误和决策。省略噪音和重复模板内容。
请返回简洁的项目符号列表，总长度不超过 {max_chars} 个字符。

工具活动：
{activity}
"""


@dataclass
class ToolObservation:
	"""One completed tool invocation ready for summarization. 等待摘要的已完成工具调用。"""

	name: str
	arguments: dict[str, Any]
	result: str
	duration_ms: int = 0
	is_error: bool = False

	def compact(self) -> str:
		args = str(self.arguments)
		result = self.result
		status = "error" if self.is_error else "ok"
		return f"- {self.name}({args}) [{status}, {self.duration_ms}ms]\n  {result}"


class ToolSummaryService:
	"""Summarizes completed tools with explicit failures. 总结已完成工具调用，失败明确报错。"""

	def __init__(self, max_chars: int = 1200, max_observations: int = 20) -> None:
		self.max_chars = max(200, int(max_chars))
		self.max_observations = max(1, int(max_observations))

	async def summarize(self, utility_model: Any, observations: list[ToolObservation]) -> str:
		items = observations[-self.max_observations :]
		if not items:
			return ""
		activity = "\n".join(item.compact() for item in items)
		if utility_model is None:
			raise ValueError("Tool summary requires a utility model")
		summary = await auxiliary_text(
			utility_model,
			TOOL_SUMMARY_PROMPT.format(activity=activity, max_chars=self.max_chars),
			purpose="context.tool_summary",
		)
		if not isinstance(summary, str) or not summary.strip():
			raise ValueError("Tool summary returned an empty summary")
		return summary.strip()


def observation_from_output(
	tool_name: str,
	arguments: dict[str, Any],
	output: ToolOutput,
	duration_ms: int,
) -> ToolObservation:
	return ToolObservation(
		name=tool_name,
		arguments=dict(arguments),
		result=output.context_view(),
		duration_ms=int(duration_ms),
		is_error=output.is_error,
	)


def tool_summaries_message(summaries: list[str]) -> dict[str, str] | None:
	lines = [item.strip() for item in summaries if item and item.strip()]
	if not lines:
		return None
	return {"role": "system", "content": "[工具摘要]\n" + "\n".join(f"- {item}" for item in lines)}

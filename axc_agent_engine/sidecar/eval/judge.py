"""LLM-as-Judge — 使用 LLM 评估输出质量"""

from __future__ import annotations

from typing import TYPE_CHECKING

from axc_agent_engine.extensions.model_provider import LLMProvider

if TYPE_CHECKING:
	from axc_agent_engine.sidecar.eval.runner import EvalCase, EvalResult

JUDGE_PROMPT = """你是一个评估助手。请评估 AI 的实际输出与期望输出的匹配程度。

用户输入：{input}
期望输出：{expected}
实际输出：{actual}

请给出 0.0-1.0 的评分和简短理由。
格式：score|理由
示例：0.8|基本正确但缺少部分细节"""


class LLMJudge:
	"""LLM 评估器"""

	def __init__(self, llm_client: LLMProvider) -> None:
		self._llm = llm_client

	async def judge(self, case: EvalCase, result: EvalResult) -> tuple[float, str]:
		"""Score a result and explain the score.
		评估单个结果，返回 (score, reason)"""
		prompt = JUDGE_PROMPT.format(
			input=case.input,
			expected=case.expected_output or "(无期望输出)",
			actual=result.actual_output or "(无输出)",
		)
		response = await self._llm.ask(prompt)
		return self._parse_response(response)

	@staticmethod
	def _parse_response(response: str) -> tuple[float, str]:
		"""Parse a model evaluation.
		解析 LLM 评估响应"""
		value, separator, reason = response.strip().partition("|")
		score = float(value.strip())
		if not 0.0 <= score <= 1.0:
			raise ValueError("Judge score must be between 0 and 1")
		return score, reason.strip() if separator else response.strip()

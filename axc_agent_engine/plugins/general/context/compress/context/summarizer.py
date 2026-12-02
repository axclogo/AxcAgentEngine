"""L3 session summary management. 第三层会话摘要管理。"""

from __future__ import annotations

from axc_agent_engine.extensions.model_calls import auxiliary_text
from axc_agent_engine.plugins.general.context.compress.context.models import ContextSummary
from axc_agent_engine.plugins.general.context.compress.prompts import SUMMARY_PROMPT


class SessionSummarizer:
	"""Fail-fast summary generator using utility_model. 通过辅助模型生成摘要，失败明确报错。"""

	def __init__(self, max_tokens: int = 800) -> None:
		self.state = ContextSummary()
		self.max_tokens = max_tokens

	async def generate(self, utility_model, conversation: list[str]) -> str:
		if utility_model is None:
			raise ValueError("Context compaction requires a utility model")
		if not conversation:
			raise ValueError("没有可压缩的轮次")
		prompt = SUMMARY_PROMPT.format(conversation="\n".join(conversation), max_length=self.max_tokens)
		content = await auxiliary_text(utility_model, prompt, purpose="context.summarizer")
		if not isinstance(content, str) or not content.strip():
			raise ValueError("Context compaction returned an empty summary")
		return content


def summary_message(summary: str) -> dict[str, str] | None:
	if not summary:
		return None
	return {"role": "system", "content": f"[会话历史摘要]\n{summary}"}

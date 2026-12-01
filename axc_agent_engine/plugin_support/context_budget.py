"""Shared context accounting before provider dispatch. 供应方发送前统一核算上下文。"""

import json
from typing import Any

from axc_agent_engine.extensions.execution_hooks import current_execution_hooks


def estimate_tokens(value: Any) -> int:
	if value is None:
		return 0
	if not isinstance(value, str):
		value = json.dumps(value, ensure_ascii=False, default=str)
	return max(1, len(value) // 4)


def message_tokens(message: dict) -> int:
	return estimate_tokens(message.get("content", "")) + sum(
		estimate_tokens(message[key]) for key in ("tool_calls", "function_call") if message.get(key)
	)


def assert_context_budget(messages: list[dict], budget: int | None, tools: list[dict] | None = None) -> None:
	used = sum(message_tokens(message) for message in messages) + estimate_tokens(tools)
	if budget is not None and used > budget:
		raise current_execution_hooks().budget_error("Model request exceeds its context window budget")

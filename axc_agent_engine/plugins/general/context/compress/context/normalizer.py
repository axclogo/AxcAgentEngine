"""L0 message normalization. 第零层消息规范化。"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from axc_agent_engine.plugin_support.context_budget import estimate_tokens

PUBLIC_MESSAGE_KEYS = {
	"role",
	"content",
	"name",
	"tool_call_id",
	"tool_calls",
	"function_call",
}


def normalize_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
	"""Validate message identity and add context metadata without discarding content. 校验消息身份并添加上下文元数据，不丢弃内容。"""
	normalized: list[dict[str, Any]] = []
	round_no = 0
	for index, raw in enumerate(messages):
		msg = _normalize_one(raw, index)
		if msg["role"] == "user":
			round_no += 1
		msg["round"] = round_no
		normalized.append(msg)
	return normalized


def public_message(message: dict[str, Any]) -> dict[str, Any]:
	"""Strip internal context metadata before sending messages to providers. 向模型供应方发送之前移除内部上下文元数据。"""
	return {k: deepcopy(v) for k, v in message.items() if k in PUBLIC_MESSAGE_KEYS}


def _normalize_one(raw: dict[str, Any], index: int) -> dict[str, Any]:
	if not isinstance(raw, dict):
		raise TypeError("Context message must be a mapping")
	role = raw.get("role")
	if not isinstance(role, str) or role not in {"system", "developer", "user", "assistant", "tool"}:
		raise ValueError("Context message has an invalid role")
	if role == "tool" and (not isinstance(raw.get("tool_call_id"), str) or not raw["tool_call_id"]):
		raise ValueError("Tool result requires its tool_call_id")
	msg = deepcopy(raw)
	msg["role"] = role
	msg.setdefault("content", "")
	msg.setdefault("created_at", index)
	msg.setdefault("token_estimate", estimate_tokens(msg.get("content", "")))
	if role == "tool":
		msg.setdefault("tool_name", raw.get("name", ""))
	return msg

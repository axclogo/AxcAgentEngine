"""L2 recent round window selection. 第二层近期会话窗口选择。"""

from __future__ import annotations

from typing import Any


def select_recent_window(messages: list[dict[str, Any]], rounds: int) -> list[dict[str, Any]]:
	"""Keep system messages and the most recent N user rounds with tool pairs. 保留系统消息、最近的用户轮次及配对工具结果。"""
	max_round = max((int(m.get("round", 0)) for m in messages), default=0)
	cutoff = max(1, max_round - max(0, rounds) + 1)
	keep = _initial_keep(messages, cutoff)
	keep |= _durable_indexes(messages)
	keep |= _paired_tool_indexes(messages, keep)
	return [message for index, message in enumerate(messages) if index in keep]


def _initial_keep(messages: list[dict[str, Any]], cutoff: int) -> set[int]:
	keep: set[int] = set()
	for index, message in enumerate(messages):
		if message.get("role") in {"system", "developer"} or int(message.get("round", 0)) >= cutoff:
			keep.add(index)
	return keep


def _paired_tool_indexes(messages: list[dict[str, Any]], keep: set[int]) -> set[int]:
	call_to_assistant: dict[str, int] = {}
	result_to_tool: dict[str, int] = {}
	for index, message in enumerate(messages):
		for call in message.get("tool_calls", []) or []:
			call_id = call.get("id")
			if call_id:
				call_to_assistant[call_id] = index
		if message.get("role") == "tool" and message.get("tool_call_id"):
			result_to_tool[message["tool_call_id"]] = index
	groups: dict[int, set[int]] = {}
	for call_id, assistant_index in call_to_assistant.items():
		group = groups.setdefault(assistant_index, {assistant_index})
		if call_id in result_to_tool:
			group.add(result_to_tool[call_id])
	for group in groups.values():
		if group & keep:
			keep.update(group)
	return keep


def _durable_indexes(messages: list[dict[str, Any]]) -> set[int]:
	keep: set[int] = set()
	for index, message in enumerate(messages):
		metadata = message.get("metadata", {})
		if isinstance(metadata, dict) and (metadata.get("durable") or metadata.get("durable_summary")):
			keep.add(index)
	return keep

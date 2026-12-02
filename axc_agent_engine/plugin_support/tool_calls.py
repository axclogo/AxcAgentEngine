"""Shared tool utilities. 工具模块公共工具函数"""

from typing import Any

from axc_agent_engine.plugin_support.json_utils import parse_json


def parse_tool_calls(tool_calls: list) -> list[dict[str, Any]]:
	"""Normalize provider tool calls.
	把 LLM 响应里的原始 tool_calls 解析成统一格式。

	        参数：
	                tool_calls：LLM 响应中的原始 tool_calls 列表。

	        返回：
	                解析后的工具调用 dict 列表，包含 id、name、arguments。"""
	parsed = []
	for tc in tool_calls:
		fn = tc.get("function", {})
		call = {"id": tc.get("id", ""), "name": fn.get("name", ""), "arguments": {}}
		try:
			call["arguments"] = parse_arguments(fn.get("arguments", "{}"))
		except (ValueError, TypeError) as exc:
			call["argument_error"] = str(exc)
		parsed.append(call)
	return parsed


def parse_arguments(raw: str) -> dict[str, Any]:
	"""Require a JSON object; reject malformed text without repair. 必须是 JSON 对象；拒绝而不修补非法文本。"""
	if not raw:
		return {}
	value = parse_json(raw)
	if not isinstance(value, dict):
		raise TypeError("Tool arguments must be a JSON object")
	return value

"""Shared tool utilities. 工具模块公共工具函数"""

from typing import Any

from axc_agent_engine.plugin_support.json_utils import parse_json


def parse_tool_calls(tool_calls: list) -> list[dict[str, Any]]:
	"""Normalize provider calls into id/name/arguments dictionaries. 将供应方调用归一为含标识、名称与参数的字典。"""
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

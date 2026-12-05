"""MCP SDK/JSON-RPC payload normalization. 规范化 MCP SDK 和 JSON-RPC 数据。"""

from typing import Any


def normalize_call_result(result: dict[str, Any]) -> Any:
	content = result.get("content", [])
	if "structuredContent" in result:
		return result
	if isinstance(content, list) and content:
		if all(item.get("type") == "text" for item in content):
			return "\n".join(item.get("text", "") for item in content)
		return content
	return result

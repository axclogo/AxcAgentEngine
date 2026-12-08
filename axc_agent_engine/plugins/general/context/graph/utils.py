"""Small pure helpers for graph plugin data shaping. 整理图插件数据的纯函数。"""

from dataclasses import dataclass
from typing import Any

from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution


def metadata(value: Any, namespace: str) -> dict[str, Any]:
	import time

	data = dict(value) if isinstance(value, dict) else {}
	data.setdefault("namespace", namespace)
	data.setdefault("updated_at", time.time())
	return data


@dataclass(frozen=True)
class GraphToolPolicy:
	"""Graph tool execution policy. 图工具执行策略。"""

	is_read_only: bool


def graph_tool(declaration: ToolDeclaration, execute: Any, *, policy: GraphToolPolicy) -> ToolDefinition:
	return ToolDefinition.from_declaration(
		declaration, ToolExecution(execute=execute, is_read_only=policy.is_read_only)
	)


def filter_metadata(value: dict[str, Any], include_metadata: bool) -> dict[str, Any]:
	if include_metadata:
		return dict(value)
	item = dict(value)
	item.pop("metadata", None)
	return item

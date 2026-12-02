"""Small pure helpers for graph plugin data shaping. 整理图插件数据的纯函数。"""

from dataclasses import dataclass
from typing import Any

from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.plugins.general.context.graph.declarations import TOOL_DESCRIPTIONS, TOOL_DISPLAY_NAMES


def metadata(value: Any, namespace: str) -> dict[str, Any]:
	import time

	data = dict(value) if isinstance(value, dict) else {}
	data.setdefault("namespace", namespace)
	data.setdefault("updated_at", time.time())
	return data


@dataclass(frozen=True)
class GraphToolPolicy:
	"""Graph tool authority declaration. 图工具的权限声明。"""

	is_read_only: bool
	capability: str
	risk_level: str


def graph_tool(
	name: str, properties: dict, required: list[str], execute: Any, *, policy: GraphToolPolicy
) -> ToolDefinition:
	return ToolDefinition(
		name=name,
		display_name=TOOL_DISPLAY_NAMES[name],
		description=TOOL_DESCRIPTIONS[name],
		parameters={
			"type": "object",
			"properties": properties,
			**({"required": required} if required else {}),
		},
		is_read_only=policy.is_read_only,
		capability=policy.capability,
		risk_level=policy.risk_level,
		execute=execute,
	)


def filter_metadata(value: dict[str, Any], include_metadata: bool) -> dict[str, Any]:
	if include_metadata:
		return dict(value)
	item = dict(value)
	item.pop("metadata", None)
	return item


def clean_text(value: Any, max_length: int) -> str:
	text = str(value or "").strip()
	if max_length <= 0:
		return ""
	return text

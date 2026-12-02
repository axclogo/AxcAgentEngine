"""Consistent tool event views across strategies. 各策略一致的工具事件视图。"""

from axc_agent_engine.extensions.events import Event
from axc_agent_engine.extensions.tool_result import ToolResult


def tool_result_event(result: ToolResult) -> Event:
	output = result.output
	artifacts = [a.to_dict() for a in output.artifacts] if output else []
	display = output.display_view() if result.success and output else result.error
	context = output.context_view() if result.success and output else result.error
	metadata = {"context_view": context, "duration_ms": result.duration_ms}
	if output is not None and "file_changes" in output.metadata:
		metadata["file_changes"] = output.metadata["file_changes"]
	return Event.tool_result(result.tool_name, result.tool_call_id, display, artifacts, metadata=metadata)

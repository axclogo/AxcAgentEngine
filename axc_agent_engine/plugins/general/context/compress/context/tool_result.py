"""L1 tool result management. 第一层工具结果管理。"""

from __future__ import annotations

from typing import Any

from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugin_support.context_budget import estimate_tokens


async def externalize_large_tool_output(
	output: ToolOutput,
	artifact_store: Any,
	artifact_threshold_tokens: int,
) -> ToolOutput:
	"""Move large tool output content to ArtifactStore when available. 有产物存储时将超大工具结果移入其中。"""
	if output.is_error or output.context_records or artifact_store is None:
		return output
	content = output._content_as_str()
	if estimate_tokens(content) <= artifact_threshold_tokens:
		return output
	artifact = await artifact_store.write_text(content, {**output.metadata}, kind=output.content_type)
	metadata = dict(output.metadata)
	metadata.update(
		{
			"externalized": True,
			"original_size": len(content),
			"artifact_id": artifact.id,
		}
	)
	return ToolOutput(
		content=output.content,
		content_type=output.content_type,
		summary=output.summary,
		llm_view=output.llm_view,
		artifacts=[*output.artifacts, artifact],
		metadata=metadata,
	)

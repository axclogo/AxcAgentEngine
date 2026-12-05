"""Graph ToolOutput presentation. 图工具结果的展示格式。"""

import json

from axc_agent_engine.plugin_support.common import artifact_store_from_context, externalize_text

from ._config import GraphConfig


class GraphPresenter:
	def __init__(self, config: GraphConfig, plugin_ctx) -> None:
		self._config = config
		self._plugin_ctx = plugin_ctx

	async def json_output(self, payload: dict, context: dict, summary: str, kind: str):
		from axc_agent_engine.extensions.tool_output import ToolOutput

		encoded = json.dumps(payload, ensure_ascii=False, default=str)
		store = artifact_store_from_context(context, self._plugin_ctx)
		content, ref = await externalize_text(
			encoded, store, self._config.max_result_bytes, {"kind": kind, "namespace": self._config.namespace}
		)
		if ref is None:
			return ToolOutput(
				content=payload,
				content_type="json",
				summary=summary,
				llm_view=encoded,
			)
		return ToolOutput(
			content=content,
			content_type="json",
			summary=summary,
			llm_view=(
				f"{summary}。完整结果已外部化；artifact_id={ref.id}，size={ref.size} bytes。"
				"请使用 artifact_read/artifact_page 读取完整记录。"
			),
			artifacts=[ref],
			metadata={"namespace": self._config.namespace, "kind": kind},
		)

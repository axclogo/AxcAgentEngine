"""Append optional execution statistics. 按配置追加执行统计。"""

from pathlib import Path
from typing import TYPE_CHECKING

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.kernel import load_manifest
from axc_agent_engine.plugins.general.output.post_process.config_schema import POST_PROCESS_CONFIG_SCHEMA

if TYPE_CHECKING:
	from axc_agent_engine.extensions.context import PluginContext
	from axc_agent_engine.extensions.execution import ExecutionContext


class PostProcessPlugin(BasePlugin):
	"""Postprocess results with optional run statistics. 执行后处理 — 可选追加执行统计"""

	category = "capability"
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	priority = 94
	config_schema = POST_PROCESS_CONFIG_SCHEMA
	tool_declarations = ()
	capability_declarations = ()

	def initialize(self, config: dict, plugin_ctx: "PluginContext") -> None:
		self._append_stats = config.get("append_stats", False)

	async def on_execution_complete(self, exec_ctx: "ExecutionContext", result: str, trace: dict) -> str:
		"""Optionally append run statistics to the result. 追加执行统计到结果末尾（可选）"""
		if not self._append_stats:
			return result
		rounds = trace["rounds"]
		input_tokens = trace["input_tokens"]
		output_tokens = trace["output_tokens"]
		stats = f"\n\n---\n执行统计: {rounds} 轮, {input_tokens}+{output_tokens} tokens"
		return result + stats

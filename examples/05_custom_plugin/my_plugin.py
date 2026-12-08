"""External statistics plugin. 外部统计插件示例。"""

from pathlib import Path

from axc_agent_engine.extensions import ToolDeclaration
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema
from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.kernel import load_manifest


class StatsPlugin(BasePlugin):
	"""Report per-run usage. 记录每次运行的工具调用次数与用量。"""

	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	category = "capability"
	priority = 50
	tool_declarations = (
		ToolDeclaration(
			"get_stats",
			"查看执行统计",
			"Show execution statistics",
			description="Return execution statistics.",
			parameters={"type": "object", "properties": {}},
			invocation="agent",
			availability=None,
		),
	)
	capability_declarations = ()

	config_schema = config_schema(
		[PluginConfigField(key="greeting", label="前缀", type="string", description="输出前缀。", default="📊")],
	)

	def initialize(self, config: dict, ctx: PluginContext) -> None:
		super().initialize(config, ctx)
		self._greeting = config.get("greeting", "📊")

	def get_tools(self) -> list[ToolDefinition]:
		return [
			ToolDefinition.from_declaration(
				self.tool_declarations[0], ToolExecution(is_read_only=True, execute=self._tool_get_stats)
			)
		]

	async def on_round_end(
		self, ctx: ExecutionContext, user_message: str, assistant_message: str, tool_calls: list
	) -> None:
		state = ctx.get_plugin_state(self.name)
		state["total_tool_calls"] = state.get("total_tool_calls", 0) + len(tool_calls)
		total_tokens = ctx.state.total_input_tokens + ctx.state.total_output_tokens
		print(
			f"{self._greeting} 第 {ctx.state.current_round} 轮: 工具调用 {len(tool_calls)} 次, 累计 tokens {total_tokens}"
		)

	async def _tool_get_stats(self, args: dict, context: dict) -> ToolOutput:
		state = context["exec_ctx"].get_plugin_state(self.name)
		return ToolOutput.json_output({"total_tool_calls": state.get("total_tool_calls", 0)})

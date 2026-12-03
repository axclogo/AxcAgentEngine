"""Programmatic Tool Calling selectable strategy. Programmatic Tool Calling 可选循环策略。"""

from pathlib import Path

from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema
from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.programs import PROGRAM_LOOP_FACTORY, ProgramExecutor
from axc_agent_engine.extensions.strategy import ExecutionLoop, ExecutionStrategyPlugin, StrategyRuntime
from axc_agent_engine.kernel import load_manifest

from .declarations import CAPABILITY_DECLARATIONS, TOOL_DECLARATIONS


class PTCPlugin(ExecutionStrategyPlugin):
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	services = (PROGRAM_LOOP_FACTORY,)
	required_resources = ("program.executor",)
	tool_declarations = TOOL_DECLARATIONS
	capability_declarations = CAPABILITY_DECLARATIONS
	config_schema = config_schema(
		manifest.id,
		manifest.name,
		manifest.description,
		[
			PluginConfigField(key="program_timeout", label="程序超时秒数", type="integer", default=60),
			PluginConfigField(key="max_output_bytes", label="程序输出上限", type="integer", default=65536),
			PluginConfigField(key="max_tool_calls", label="单程序工具调用上限", type="integer", default=100),
		],
	)

	def initialize(self, config: dict, plugin_ctx: PluginContext) -> None:
		super().initialize(config, plugin_ctx)
		self.executor = plugin_ctx.resources.require(self.required_resources[0], ProgramExecutor)
		self.settings = {field.key: config.get(field.key, field.default) for field in self.config_schema.fields}
		if any(type(value) is not int or value < 1 for value in self.settings.values()):
			raise ValueError("Program limits must be positive integers")

	def inject_context(self, exec_ctx: ExecutionContext, topic: str = "") -> str:
		info = exec_ctx.runtime.agent_info
		if info is None or info.strategy != self.name:
			return ""
		return (
			"当前使用 PTC 模式。通过 run_code 中的 tools.call 或 tools.batch 组织普通工具调用，使用循环、条件"
			"与聚合处理结果。每项结果先检查 success，打印下一步决策需要的信息。程序变量不跨轮保留；结束运行的提交工具必须直接调用，不放进程序。"
		)

	def inspection_settings(self) -> dict:
		return dict(self.settings)

	def create_loop(self, runtime: StrategyRuntime) -> ExecutionLoop:
		return runtime.context.services.require(PROGRAM_LOOP_FACTORY)(runtime, self.executor, "ptc", self.settings)

"""Evaluate completed rounds and inject corrections when needed. 自我反思插件 — 每轮结束后评估执行质量，发现问题注入纠正提示"""

from pathlib import Path
from typing import TYPE_CHECKING

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.model_calls import AUXILIARY_MODEL, auxiliary_text
from axc_agent_engine.kernel import load_manifest
from axc_agent_engine.plugins.general.reasoning.reflexion.config_schema import REFLEXION_CONFIG_SCHEMA

if TYPE_CHECKING:
	from axc_agent_engine.extensions.context import PluginContext
	from axc_agent_engine.extensions.execution import ExecutionContext

from axc_agent_engine.plugins.general.reasoning.reflexion.prompts import REFLECT_PROMPT


class ReflexionPlugin(BasePlugin):
	"""Evaluate each round and inject corrective guidance. 自我反思插件 — 每轮自评，发现问题注入纠正"""

	category = "capability"
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	services = (AUXILIARY_MODEL,)
	priority = 85
	config_schema = REFLEXION_CONFIG_SCHEMA
	tool_declarations = ()
	capability_declarations = ()

	def initialize(self, config: dict, plugin_ctx: "PluginContext") -> None:
		self._llm = plugin_ctx.default_model if plugin_ctx.utility_model is None else plugin_ctx.utility_model
		self._start_after_round = config.get("start_after_round", 3)

	def inject_context(self, exec_ctx: "ExecutionContext", topic: str = "") -> str:
		reflection = exec_ctx.get_plugin_state(self.name).get("reflection", "")
		return f"【上轮反思】{reflection}" if reflection else ""

	async def transform_messages(
		self, messages: list[dict], exec_ctx: "ExecutionContext", current_message: str = ""
	) -> list[dict]:
		reflection = self.inject_context(exec_ctx)
		if not reflection:
			return messages
		index = next((i for i, msg in enumerate(messages) if msg.get("role") != "system"), len(messages))
		return [*messages[:index], {"role": "system", "content": reflection}, *messages[index:]]

	async def on_execution_end(self, exec_ctx: "ExecutionContext", result: str, error: str) -> None:
		"""Reflect on the whole run at completion. 执行结束时做整体反思"""
		if error:
			exec_ctx.get_plugin_state(self.name)["reflection"] = f"执行出错: {error}"

	async def on_round_end(
		self, exec_ctx: "ExecutionContext", user_message: str, assistant_message: str, tool_calls: list[dict]
	) -> None:
		if exec_ctx.state.current_round < self._start_after_round:
			return
		if not tool_calls:
			exec_ctx.get_plugin_state(self.name)["reflection"] = ""
			return
		calls_summary = ", ".join(tc.get("name", "unknown") for tc in tool_calls)
		prompt = REFLECT_PROMPT.format(
			calls=calls_summary,
			result=assistant_message,
		)
		content = await auxiliary_text(self._llm, prompt, purpose="reflexion.plugin")
		if not isinstance(content, str) or not content.strip():
			raise ValueError("Reflection returned an empty response")
		exec_ctx.get_plugin_state(self.name)["reflection"] = "" if content.strip() == "无问题" else content

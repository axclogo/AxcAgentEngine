"""自定义插件示例：展示如何开发和使用外部插件"""

import asyncio
import os

from my_plugin import StatsPlugin

from axc_agent_engine.adapters.llm.client import OpenAIClient
from axc_agent_engine.adapters.llm.config import LLMConfig
from axc_agent_engine.bundles.builtin import BuiltinToolsPlugin, PORPlugin
from axc_agent_engine.bundles.default import create_agent_host
from axc_agent_engine.extensions.events import EventType
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.plugins.agent_runtime.registry import PluginRegistry


def _agent_models() -> AgentModels:
	return AgentModels(
		default=OpenAIClient(
			LLMConfig(
				base_url=os.environ["AXC_LLM_BASE_URL"],
				api_key=os.environ["AXC_LLM_API_KEY"],
				model=os.environ.get("AXC_LLM_MODEL", "gpt-4o"),
			)
		)
	)


async def main():
	registry = PluginRegistry()
	registry.register_many([PORPlugin, BuiltinToolsPlugin, StatsPlugin])
	engine = create_agent_host(plugin_registry=registry)
	agent = engine.load_agent_template(os.path.join(os.path.dirname(__file__), "agent.yaml")).instantiate(
		models=_agent_models()
	)
	async for event in agent.stream("用 Python 算 1+1，然后查看统计"):
		if event.type == EventType.STREAM_DELTA:
			print(event.content, end="", flush=True)
		elif event.type == EventType.DONE:
			print()
	await engine.close()


if __name__ == "__main__":
	asyncio.run(main())

"""工具调用示例：Agent 使用 Python 执行代码"""

import asyncio
import os

from axc_agent_engine.adapters.llm.client import OpenAIClient
from axc_agent_engine.adapters.llm.config import LLMConfig
from axc_agent_engine.adapters.storage.artifact_store import InMemoryArtifactStore
from axc_agent_engine.bundles.builtin import BuiltinToolsPlugin, PORPlugin, RiskGuardPlugin, SafetyPlugin
from axc_agent_engine.bundles.default import create_agent_host
from axc_agent_engine.extensions.events import EventType
from axc_agent_engine.extensions.execution import ExecutionServices
from axc_agent_engine.extensions.host import HostServices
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
	registry.register_many([PORPlugin, BuiltinToolsPlugin, SafetyPlugin, RiskGuardPlugin])
	engine = create_agent_host(
		plugin_registry=registry,
		services=HostServices(execution=ExecutionServices(artifact_store=InMemoryArtifactStore())),
	)
	agent = engine.load_agent_template(os.path.join(os.path.dirname(__file__), "agent.yaml")).instantiate(
		models=_agent_models()
	)
	async for event in agent.stream("用 Python 计算斐波那契数列前 10 项"):
		if event.type == EventType.STREAM_DELTA:
			print(event.content, end="", flush=True)
		elif event.type == EventType.TOOL_CALL:
			print(f"\n[工具: {event.tool_name}]")
		elif event.type == EventType.TOOL_RESULT:
			print(f"[结果: {event.content[:200]}]")
		elif event.type == EventType.DONE:
			print()
	await engine.close()


if __name__ == "__main__":
	asyncio.run(main())

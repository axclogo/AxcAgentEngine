"""示例：红蓝对抗模式 — 攻防演练"""

import asyncio
import os

from axc_agent_engine.adapters.llm.client import OpenAIClient
from axc_agent_engine.adapters.llm.config import LLMConfig
from axc_agent_engine.bundles.builtin import PORPlugin
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.plugins.agent_runtime.registry import PluginRegistry
from axc_agent_engine.plugins.task_runtime.contracts import TASKS
from axc_agent_engine.sidecar.multi_agent import MultiAgentSession, SessionConfig, SessionMode
from examples.task_host import discussion_host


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
	registry.register(PORPlugin)
	engine, contract_factory = await discussion_host(registry, "某电商平台的安全攻防演练")
	models = _agent_models()
	base = os.path.dirname(__file__)
	red = engine.load_agent_template(os.path.join(base, "agent_red.yaml")).instantiate(models=models)
	blue = engine.load_agent_template(os.path.join(base, "agent_blue.yaml")).instantiate(models=models)
	session = MultiAgentSession(
		agents=[red, blue],
		runtime=engine.capabilities.require(TASKS),
		contract_factory=contract_factory,
		config=SessionConfig(
			mode=SessionMode.REDBLUE,
			topic="某电商平台的安全攻防演练",
			max_rounds=6,
			persona={
				"red-team": {"team": "red", "role": "攻击方", "stance": "寻找漏洞"},
				"blue-team": {"team": "blue", "role": "防守方", "stance": "加固防线"},
			},
		),
	)
	async for event in session.stream():
		if event.type == "message":
			print(f"\n[{event.agent_name}] {event.content}")
		elif event.type == "done":
			print(f"\n--- 演练结束：{event.content} ---")
	await engine.close()


if __name__ == "__main__":
	asyncio.run(main())

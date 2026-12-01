"""示例：Supervisor 模式 — 管理者分配任务"""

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
	engine, contract_factory = await discussion_host(
		registry, "设计一个用户反馈系统的技术方案", supervisor="supervisor"
	)
	models = _agent_models()
	base = os.path.dirname(__file__)
	sup = engine.load_agent_template(os.path.join(base, "agent_supervisor.yaml")).instantiate(models=models)
	pm = engine.load_agent_template(os.path.join(base, "agent_pm.yaml")).instantiate(models=models)
	dev = engine.load_agent_template(os.path.join(base, "agent_dev.yaml")).instantiate(models=models)
	session = MultiAgentSession(
		agents=[pm, dev],
		runtime=engine.capabilities.require(TASKS),
		contract_factory=contract_factory,
		config=SessionConfig(
			mode=SessionMode.SUPERVISOR,
			topic="设计一个用户反馈系统的技术方案",
			max_rounds=6,
			supervisor=sup,
		),
	)
	async for event in session.stream():
		if event.type == "message":
			print(f"\n[{event.agent_name}] {event.content}")
		elif event.type == "done":
			print(f"\n--- 讨论结束：{event.content} ---")
	await engine.close()


if __name__ == "__main__":
	asyncio.run(main())

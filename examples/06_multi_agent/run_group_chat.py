"""示例：群聊模式 — 多 Agent 轮流讨论"""

import asyncio
import os

from axc_agent_engine.host import (
	AgentModels,
	PluginRegistry,
	PORPlugin,
)
from axc_agent_engine.sidecar.multi_agent import MultiAgentSession, SessionConfig, SessionMode
from examples.model_host import model_from_environment as _agent_models
from examples.task_host import discussion_host


async def main(models: AgentModels | None = None):
	owned_model = models is None
	models = _agent_models() if models is None else models
	registry = PluginRegistry()
	registry.register_plugin(PORPlugin)
	host, contract_factory = await discussion_host(registry, "设计一个用户反馈系统")
	try:
		base = os.path.dirname(__file__)
		pm = await host.load_agent_template(os.path.join(base, "agent_pm.yaml")).instantiate(models=models)
		dev = await host.load_agent_template(os.path.join(base, "agent_dev.yaml")).instantiate(models=models)
		session = MultiAgentSession(
			agents=[pm, dev],
			runtime=host.tasks,
			contract_factory=contract_factory,
			config=SessionConfig(
				mode=SessionMode.GROUP_CHAT,
				topic="设计一个用户反馈系统",
				max_rounds=4,
			),
		)
		async for event in session.stream():
			if event.type == "message":
				print(f"\n[{event.agent_name}] {event.content}")
			elif event.type == "done":
				print(f"\n--- 讨论结束：{event.content} ---")
	finally:
		await host.close()
		if owned_model:
			await models.default.close()


if __name__ == "__main__":
	asyncio.run(main())

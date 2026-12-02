"""示例：红蓝对抗模式 — 攻防演练"""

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
	host, contract_factory = await discussion_host(registry, "某电商平台的安全攻防演练")
	try:
		base = os.path.dirname(__file__)
		red = await host.load_agent_template(os.path.join(base, "agent_red.yaml")).instantiate(models=models)
		blue = await host.load_agent_template(os.path.join(base, "agent_blue.yaml")).instantiate(models=models)
		session = MultiAgentSession(
			agents=[red, blue],
			runtime=host.tasks,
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
	finally:
		await host.close()
		if owned_model:
			await models.default.close()


if __name__ == "__main__":
	asyncio.run(main())

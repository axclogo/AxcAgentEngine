"""示例：辩论模式 — 正反方交替辩论"""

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
	host, contract_factory = await discussion_host(registry, "AI 是否会在 10 年内取代大部分白领工作")
	try:
		base = os.path.dirname(__file__)
		pro = await host.load_agent_template(os.path.join(base, "agent_pro.yaml")).instantiate(models=models)
		con = await host.load_agent_template(os.path.join(base, "agent_con.yaml")).instantiate(models=models)
		session = MultiAgentSession(
			agents=[pro, con],
			runtime=host.tasks,
			contract_factory=contract_factory,
			config=SessionConfig(
				mode=SessionMode.DEBATE,
				topic="AI 是否会在 10 年内取代大部分白领工作",
				max_rounds=6,
				utility_model=models.default,
			),
		)
		async for event in session.stream():
			if event.type == "message":
				print(f"\n[{event.agent_name}] {event.content}")
			elif event.type == "done":
				print(f"\n--- 辩论结束：{event.content} ---")
	finally:
		await host.close()
		if owned_model:
			await models.default.close()


if __name__ == "__main__":
	asyncio.run(main())

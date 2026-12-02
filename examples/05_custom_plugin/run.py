"""注册外部行为插件 / Register an external behavior plugin."""

import asyncio
from pathlib import Path

from axc_agent_engine.host import AgentModels, PluginRegistry, ReActPlugin, create_host
from examples.model_host import model_from_environment

from .my_plugin import StatsPlugin

PROMPT = "调用 get_stats 查看本次运行统计。"


async def main(models: AgentModels | None = None):
	owned_model = models is None
	models = model_from_environment() if models is None else models
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, StatsPlugin])
	host = create_host(plugin_registry=registry)
	try:
		template = host.load_agent_template(str(Path(__file__).with_name("agent.yaml")))
		agent = await template.instantiate(models=models)
		answer = await agent.run(PROMPT)
		print(answer)
		return answer
	finally:
		await host.close()
		if owned_model:
			await models.default.close()


if __name__ == "__main__":
	asyncio.run(main())

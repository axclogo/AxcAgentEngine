"""Run the selected strategy. 运行模板显式选择的循环。"""

import asyncio
from pathlib import Path

from axc_agent_engine.host import (
	AgentModels,
	Host,
	PluginRegistry,
	PORPlugin,
	create_host,
)
from examples.model_host import model_from_environment

from .single_reply import SingleReplyPlugin


def create_example_host() -> Host:
	registry = PluginRegistry()
	registry.register_plugins([SingleReplyPlugin, PORPlugin])
	return create_host(plugin_registry=registry)


async def main(models: AgentModels | None = None) -> str:
	owned_model = models is None
	models = model_from_environment() if models is None else models
	host = create_example_host()
	try:
		template = host.load_agent_template(str(Path(__file__).with_name("agent.yaml")))
		agent = await template.instantiate(models=models)
		answer = await agent.run("循环插件负责什么？")
		print(answer)
		return answer
	finally:
		await host.close()
		if owned_model:
			await models.default.close()


if __name__ == "__main__":
	asyncio.run(main())

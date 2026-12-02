"""逐条消费事件 / Consume events incrementally."""

import asyncio
from pathlib import Path

from axc_agent_engine.host import AgentModels, EventType, PluginRegistry, ReActPlugin, create_host
from examples.model_host import model_from_environment

PROMPT = "用两句话说明流式输出。"


async def main(models: AgentModels | None = None):
	owned_model = models is None
	models = model_from_environment() if models is None else models
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin])
	host = create_host(plugin_registry=registry)
	try:
		template = host.load_agent_template(str(Path(__file__).with_name("agent.yaml")))
		agent = await template.instantiate(models=models)
		terminal = None
		async for event in agent.stream_run(PROMPT):
			print(event.type.value, event.content)
			if event.type == EventType.ERROR:
				raise RuntimeError(event.content)
			if event.type == EventType.DONE:
				terminal = event.content
		if terminal is None:
			raise RuntimeError("Example ended without DONE")
		return terminal
	finally:
		await host.close()
		if owned_model:
			await models.default.close()


if __name__ == "__main__":
	asyncio.run(main())

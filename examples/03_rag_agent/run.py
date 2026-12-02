"""增加本地检索 / Add local retrieval."""

import asyncio
from pathlib import Path

from axc_agent_engine.host import AgentModels, KnowledgePlugin, PluginRegistry, ReActPlugin, create_host
from examples.model_host import model_from_environment

PROMPT = "请用 knowledge_search 检索 AxcAgentEngine 支持哪些 LLM。"


async def main(models: AgentModels | None = None):
	owned_model = models is None
	models = model_from_environment() if models is None else models
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, KnowledgePlugin])
	host = create_host(plugin_registry=registry)
	try:
		template = host.load_agent_template(str(Path(__file__).with_name("agent.yaml")))
		agent = await template.instantiate(
			models=models, overrides={"runtime.workspace": str(Path(__file__).parent.resolve())}
		)
		answer = await agent.run(PROMPT)
		print(answer)
		return answer
	finally:
		await host.close()
		if owned_model:
			await models.default.close()


if __name__ == "__main__":
	asyncio.run(main())

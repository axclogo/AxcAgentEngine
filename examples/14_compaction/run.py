"""Create and inspect an explicit conversation summary boundary. 创建并查询明确的对话摘要边界。"""

import asyncio
from pathlib import Path

from axc_agent_engine.host import (
	AgentModels,
	CompressPlugin,
	HostServices,
	InMemoryKVStore,
	PluginRegistry,
	ReActPlugin,
	create_host,
)
from examples.model_host import model_from_environment


async def main(models: AgentModels | None = None):
	owned_model = models is None
	models = model_from_environment() if models is None else models
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, CompressPlugin])
	host = create_host(plugin_registry=registry, services=HostServices(kv_store=InMemoryKVStore()))
	try:
		agent = await host.load_agent_template(str(Path(__file__).with_name("agent.yaml"))).instantiate(models=models)
		await agent.run("记下今天要写说明文档。", session_id="docs")
		await agent.run("说明文档需要中文和英文。", session_id="docs")
		state = await agent.compact_session("docs")
		print(state.summary, state.rounds_covered)
		return await agent.get_compaction_state("docs")
	finally:
		await host.close()
		if owned_model:
			await models.default.close()


if __name__ == "__main__":
	asyncio.run(main())

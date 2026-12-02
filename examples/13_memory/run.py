"""Recall scoped memory after removing conversation history. 清除对话后仍召回身份范围内的记忆。"""

import asyncio
from pathlib import Path

from axc_agent_engine.host import (
	AgentModels,
	HostServices,
	InMemoryKVStore,
	MemoryPlugin,
	PluginRegistry,
	ReActPlugin,
	RunOptions,
	create_host,
)
from examples.model_host import model_from_environment


async def main(models: AgentModels | None = None):
	owned_model = models is None
	models = model_from_environment() if models is None else models
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, MemoryPlugin])
	store = InMemoryKVStore()
	host = create_host(plugin_registry=registry, services=HostServices(kv_store=store))
	try:
		agent = await host.load_agent_template(str(Path(__file__).with_name("agent.yaml"))).instantiate(models=models)
		options = RunOptions(metadata={"tenant_id": "demo", "user_id": "alice"})
		await agent.run("用 memory_add 记住：我喜欢乌龙茶。", session_id="first", options=options)
		await agent.clear_sessions()
		answer = await agent.run("我喜欢喝什么？", session_id="second", options=options)
		print(answer)
		return answer, await store.list_keys("memory:")
	finally:
		await host.close()
		if owned_model:
			await models.default.close()


if __name__ == "__main__":
	asyncio.run(main())

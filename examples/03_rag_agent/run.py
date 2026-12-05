"""Mount a host-owned persistent WenSuo index. 挂载宿主持有的持久化文索索引。"""

import asyncio
from contextlib import AsyncExitStack
from pathlib import Path

from axc_agent_engine.host import AgentModels, KnowledgePlugin, PluginRegistry, ReActPlugin, create_host
from axc_agent_engine.plugins.general.context.knowledge.host import WenSuoKnowledgeIndex
from examples.model_host import model_from_environment


async def main(models: AgentModels | None = None, root: str | Path | None = None, index=None):
	owned_model = models is None
	models = model_from_environment() if models is None else models
	root = Path(__file__).parent if root is None else Path(root)
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, KnowledgePlugin])
	async with AsyncExitStack() as stack:
		if owned_model:
			stack.push_async_callback(models.default.close)
		if index is None:
			from axc_wensuo import KnowledgeBase

			index = await stack.enter_async_context(WenSuoKnowledgeIndex(lambda: KnowledgeBase(root)))
		host = create_host(plugin_registry=registry)
		stack.push_async_callback(host.close)
		template = host.load_agent_template(Path(__file__).with_name("agent.yaml"))
		agent = await template.instantiate(
			models=models, mounts={"knowledge.index": index}, overrides={"plugins.knowledge.mode": index.mode}
		)
		answer = await agent.run(
			"请用 knowledge_search 检索 AxcAgentEngine 支持哪些 LLM，再用 knowledge_read 核对原文。"
			"携带搜索引用中的文档 ID 和版本哈希；如有 next_offset 可继续阅读，回答时标明出处。"
		)
		print(answer)
		return answer


if __name__ == "__main__":
	asyncio.run(main())

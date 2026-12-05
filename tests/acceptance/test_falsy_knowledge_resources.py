"""Use empty host resources through actual agents. 通过真实 Agent 使用合法的空宿主资源。"""

import sys

from axc_agent_engine.host import AgentModels, KnowledgePlugin, PluginRegistry, ReActPlugin, create_host
from axc_agent_engine.plugins.general.context.knowledge.host import (
	ExternalEmbeddingKnowledgeIndex,
	KnowledgeDocument,
	KnowledgeSearchResponse,
	RetrievalResult,
)
from tests.docs.models import ScriptedModel, tool


class MountedIndex(list):
	mode = "External-Embedding"

	def __init__(self):
		super().__init__()
		self.queries = []

	async def search_with_trace(self, request):
		self.queries.append(request.query)
		return KnowledgeSearchResponse(list(self))


class CachedEmbedding(dict):
	def __init__(self):
		super().__init__()
		self.inputs = []

	async def embed(self, texts):
		self.inputs.append(texts)
		return [[1.0, 0.0] for text in texts]


class CachedReranker(dict):
	def __init__(self):
		super().__init__()
		self.queries = []

	async def rerank(self, query, results, top_k):
		self.queries.append(query)
		return results[:top_k]


async def knowledge_agent(tmp_path, mounts, model):
	config = tmp_path / "knowledge.yaml"
	config.write_text(
		"name: knowledge\nruntime:\n  allowed_capabilities: [knowledge_read]\n"
		"plugins:\n  react: {enabled: true}\n  knowledge: {enabled: true, mode: External-Embedding}\n"
	)
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, KnowledgePlugin])
	host = create_host(plugin_registry=registry)
	try:
		agent = await host.load_agent_template(config).instantiate(models=AgentModels(default=model), mounts=mounts)
	finally:
		if sys.exception() is not None:
			await host.close()
	return host, agent


def requested_searches(count):
	return ScriptedModel(
		[
			entry
			for index in range(count)
			for entry in ([tool("knowledge_search", {"query": "guide"}, f"search-{index}")], "searched")
		]
	)


def results_seen(model):
	messages = model.requests[-1][0]
	return next(message["content"] for message in reversed(messages) if message["role"] == "tool")


async def test_empty_mounted_index_can_be_populated_after_agent_creation(tmp_path):
	store = MountedIndex()
	model = requested_searches(2)
	host, agent = await knowledge_agent(tmp_path, {"knowledge.index": store}, model)
	try:
		assert await agent.run("first") == "searched"
		assert len(store.queries) == 1
		store.append(RetrievalResult("guide", "guide result", 1.0, "external"))
		assert await agent.run("second") == "searched"
		assert len(store.queries) == 2
		assert "guide result" in str(results_seen(model))
	finally:
		await host.close()
	assert store[0].id == "guide" and not model.closed


async def test_external_mode_uses_empty_embedding_and_reranker_caches(tmp_path):
	embedding, reranker = CachedEmbedding(), CachedReranker()
	index = ExternalEmbeddingKnowledgeIndex(embedding, reranker)
	model = requested_searches(1)
	host, agent = await knowledge_agent(tmp_path, {"knowledge.index": index}, model)
	try:
		await index.add_documents([KnowledgeDocument("local", "guide result")])
		assert await agent.run("lookup") == "searched"
		assert embedding.inputs == [["guide result"], ["guide"]]
		assert reranker.queries == ["guide"]
		assert "guide result" in str(results_seen(model))
	finally:
		await host.close()
	assert (await index.search("guide"))[0].id == "local"

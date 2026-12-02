"""Use empty host resources through actual agents. 通过真实 Agent 使用合法的空宿主资源。"""

import sys

import pytest
import yaml

from axc_agent_engine.host import AgentModels, KnowledgePlugin, PluginRegistry, ReActPlugin, create_host
from axc_agent_engine.plugins.general.context.knowledge._support.retrieval import HybridRetriever
from axc_agent_engine.plugins.general.context.knowledge.host import RetrievalResult
from tests.docs.models import ScriptedModel, tool


class MountedIndex(list):
	def __init__(self):
		super().__init__()
		self.queries = []

	async def search(self, request):
		self.queries.append(request.query)
		return list(self)


class MountedVectors(list):
	def __init__(self):
		super().__init__()
		self.queries = []

	async def search(self, vector, top_k=5):
		self.queries.append(vector)
		return list(self)[:top_k]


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
		"plugins:\n  react: {enabled: true}\n  knowledge: {enabled: true}\n"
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


@pytest.mark.parametrize("source", ["index", "vector_store"])
async def test_empty_mounted_store_can_be_populated_after_agent_creation(tmp_path, source):
	store = MountedIndex() if source == "index" else MountedVectors()
	embedding = CachedEmbedding()
	model = requested_searches(2)
	mounts = {f"knowledge.{source}": store, "knowledge.embedding": embedding}
	host, agent = await knowledge_agent(tmp_path, mounts, model)
	try:
		assert await agent.run("first") == "searched"
		assert len(store.queries) == 1
		store.append({"id": "guide", "text": "guide result", "score": 1.0})
		assert await agent.run("second") == "searched"
		assert len(store.queries) == 2
		assert "guide result" in str(results_seen(model))
		if source == "vector_store":
			assert embedding.inputs == [["guide"], ["guide"]]
	finally:
		await host.close()
	assert store[0]["id"] == "guide" and not model.closed


async def test_local_documents_use_empty_embedding_and_reranker_caches(tmp_path):
	embedding, reranker = CachedEmbedding(), CachedReranker()
	model = requested_searches(1)
	host, agent = await knowledge_agent(
		tmp_path,
		{
			"knowledge.documents": [{"id": "local", "text": "guide result"}],
			"knowledge.embedding": embedding,
			"knowledge.reranker": reranker,
		},
		model,
	)
	try:
		assert await agent.run("lookup") == "searched"
		assert embedding.inputs == [["guide result"], ["guide"]]
		assert reranker.queries == ["guide"]
		assert "guide result" in str(results_seen(model))
	finally:
		await host.close()


async def test_empty_document_mount_is_valid_and_accepts_documents_before_first_run(tmp_path):
	documents = []
	model = requested_searches(1)
	host, agent = await knowledge_agent(tmp_path, {"knowledge.documents": documents}, model)
	try:
		documents.append({"id": "local", "text": "guide result"})
		assert await agent.run("lookup") == "searched"
		assert "guide result" in str(results_seen(model))
	finally:
		await host.close()


class SizedUtilityModel(ScriptedModel):
	def __len__(self):
		return len(self.requests)


@pytest.mark.parametrize("feature", ["query_rewrite", "rerank"])
async def test_empty_sized_utility_model_runs_configured_knowledge_feature(tmp_path, feature):
	path = tmp_path / "knowledge.yaml"
	options = {"query_rewrite": {"enabled": True}} if feature == "query_rewrite" else {"rerank": {"mode": "llm"}}
	path.write_text(
		yaml.safe_dump(
			{
				"name": "knowledge",
				"runtime": {"allowed_capabilities": ["knowledge_read"]},
				"plugins": {"react": {"enabled": True}, "knowledge": {"enabled": True, **options}},
			}
		)
	)
	utility = SizedUtilityModel(['["guide details"]' if feature == "query_rewrite" else "[0.9]"])
	model = requested_searches(1)
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, KnowledgePlugin])
	host = create_host(plugin_registry=registry)
	assert not utility
	try:
		agent = await host.load_agent_template(path).instantiate(
			models=AgentModels(default=model, utility=utility),
			mounts={"knowledge.documents": [{"id": "guide", "text": "guide result"}]},
		)
		assert await agent.run("lookup") == "searched"
		assert len(utility.requests) == 1
		assert "guide result" in str(results_seen(model))
	finally:
		await host.close()
	assert not utility.closed and not model.closed


class SizedSearchCallback(list):
	def __init__(self, result):
		super().__init__()
		self.result = result

	async def __call__(self, *args):
		self.append(args)
		return self.result


async def test_mounted_pipeline_uses_empty_sized_search_callbacks(tmp_path):
	result = RetrievalResult(id="guide", text="guide result", score=1.0, retrieval="mounted")
	rewrite = SizedSearchCallback(["guide expanded"])
	vector = SizedSearchCallback([result])
	rerank = SizedSearchCallback([result])
	index = HybridRetriever([], vector_search=vector, reranker=rerank, query_rewriter=rewrite)
	model = requested_searches(1)
	host, agent = await knowledge_agent(tmp_path, {"knowledge.index": index}, model)
	try:
		assert await agent.run("lookup") == "searched"
		assert rewrite[0][0] == "guide"
		assert [call[0] for call in vector] == ["guide", "guide expanded"]
		assert rerank[0][0] == "guide"
		assert "guide result" in str(results_seen(model))
	finally:
		await host.close()

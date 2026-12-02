"""Preserve knowledge indexes when host resources fail. 宿主资源失败时保留一致的知识索引。"""

import pytest

from axc_agent_engine.host import (
	AgentModels,
	InvalidArgumentError,
	KnowledgePlugin,
	MissingServiceError,
	PluginRegistry,
	ProviderContractError,
	ReActPlugin,
	RunOptions,
	create_host,
)
from axc_agent_engine.plugins.general.context.knowledge.host import (
	HashEmbeddingClient,
	InMemoryKnowledgeIndexStore,
	KnowledgeDocument,
)
from tests.docs.models import ScriptedModel, tool


class ControlledEmbedding:
	def __init__(self):
		self.error = None
		self.override = None
		self.calls = []

	async def embed(self, texts):
		self.calls.append(texts)
		if self.error is not None:
			raise self.error
		if self.override is not None:
			return self.override
		return await HashEmbeddingClient().embed(texts)


async def test_vector_queries_require_explicit_embedding_but_plain_bm25_does_not():
	index = InMemoryKnowledgeIndexStore()
	assert await index.vector_search("Mercury") == []
	document = KnowledgeDocument("planet", "Mercury observations")
	index.set_documents([document])
	assert (await index.search("Mercury"))[0].id == "planet"
	with pytest.raises(MissingServiceError, match="embedding_client"):
		await index.vector_search("Mercury")
	embeddings = await HashEmbeddingClient().embed([document.text])
	index.set_documents([document], embeddings)
	with pytest.raises(MissingServiceError, match="embedding_client"):
		await index.search("Mercury")
	explicit = InMemoryKnowledgeIndexStore(embedding_client=HashEmbeddingClient())
	explicit.set_documents([document], embeddings)
	assert (await explicit.vector_search("Mercury"))[0].id == "planet"
	await index.upsert_documents([KnowledgeDocument("planet", "Venus observations")])
	assert (await index.search("Venus"))[0].text == "Venus observations"


@pytest.mark.parametrize("operation", ["set", "upsert"])
@pytest.mark.parametrize("count", [0, 1, 3])
async def test_supplied_vector_count_rejected_before_index_changes(operation, count):
	embedding = ControlledEmbedding()
	index = InMemoryKnowledgeIndexStore(embedding_client=embedding)
	await index.add_documents([KnowledgeDocument("saved", "Original receipt")])
	documents = [KnowledgeDocument("one", "first"), KnowledgeDocument("two", "second")]
	with pytest.raises(InvalidArgumentError, match="one vector per document"):
		if operation == "set":
			index.set_documents(documents, [[1.0]] * count)
		else:
			await index.upsert_documents(documents, [[1.0]] * count)
	assert [document.id for document in await index.list_documents()] == ["saved"]
	assert (await index.bm25_search("receipt"))[0].id == "saved"
	assert len(embedding.calls) == 1


@pytest.mark.parametrize("failure", ["io", "short", "extra"])
async def test_failed_embedding_update_keeps_old_index_queryable_and_recovery_visible_to_agent(tmp_path, failure):
	embedding = ControlledEmbedding()
	index = InMemoryKnowledgeIndexStore(embedding_client=embedding)
	await index.add_documents([KnowledgeDocument("planet", "Mercury observations Thursday")])
	original = OSError("embedding backend unavailable")
	embedding.error = original if failure == "io" else None
	embedding.override = None if failure == "io" else ([] if failure == "short" else [[1.0], [2.0]])
	with pytest.raises(OSError if failure == "io" else ProviderContractError) as caught:
		await index.upsert_documents([KnowledgeDocument("planet", "Venus observations Friday")])
	if failure == "io":
		assert caught.value is original
	assert [document.text for document in await index.list_documents()] == ["Mercury observations Thursday"]
	assert (await index.bm25_search("Mercury"))[0].text == "Mercury observations Thursday"
	assert await index.bm25_search("Venus") == []
	embedding.error = embedding.override = None
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, KnowledgePlugin])
	host = create_host(plugin_registry=registry)
	path = tmp_path / "reader.yaml"
	path.write_text(
		"name: reader\nruntime: {allowed_capabilities: [knowledge_read]}\n"
		"plugins: {react: {enabled: true}, knowledge: {enabled: true}}"
	)
	model = ScriptedModel(
		[
			[tool("knowledge_search", {"query": "Mercury"})],
			"Thursday",
			[tool("knowledge_search", {"query": "Venus"})],
			"Friday",
		]
	)
	try:
		agent = await host.load_agent_template(path).instantiate(
			models=AgentModels(default=model), mounts={"knowledge.index": index}
		)
		assert await agent.run("read saved source", options=RunOptions(stream=False)) == "Thursday"
		assert "Mercury observations Thursday" in model.requests[-1][0][-1]["content"]
		await index.upsert_documents([KnowledgeDocument("planet", "Venus observations Friday")])
		assert await agent.run("read updated source", options=RunOptions(stream=False)) == "Friday"
		assert "Venus observations Friday" in model.requests[-1][0][-1]["content"]
	finally:
		await host.close()
	assert (await index.vector_search("Venus"))[0].text == "Venus observations Friday"


@pytest.mark.parametrize("vectors", [[], [[1.0], [2.0]]])
async def test_query_embedding_count_must_match_the_single_query(vectors):
	embedding = ControlledEmbedding()
	index = InMemoryKnowledgeIndexStore(embedding_client=embedding)
	await index.add_documents([KnowledgeDocument("planet", "Mercury observations")])
	embedding.override = vectors
	with pytest.raises(ProviderContractError, match="one vector per query"):
		await index.vector_search("Mercury")
	embedding.override = None
	assert (await index.vector_search("Mercury"))[0].id == "planet"

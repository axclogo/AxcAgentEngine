"""Exercise external embeddings and optional callbacks. 验证外部向量模型及可选回调。"""

import pytest

from axc_agent_engine.host import ProviderContractError
from axc_agent_engine.plugins.general.context.knowledge.host import (
	ExternalEmbeddingKnowledgeIndex,
	KnowledgeDocument,
	KnowledgeSearchRequest,
)
from tests.knowledge import KeywordEmbedding


class RecordingEmbedding(KeywordEmbedding):
	def __init__(self):
		self.calls = []

	async def embed(self, texts):
		self.calls.append(texts)
		return await super().embed(texts)


async def test_chosen_model_embeds_documents_and_queries():
	embedding = RecordingEmbedding()
	index = ExternalEmbeddingKnowledgeIndex(embedding)
	await index.add_documents(
		[KnowledgeDocument("python", "Python guide"), KnowledgeDocument("planet", "Mercury observations")]
	)
	response = await index.search_with_trace(KnowledgeSearchRequest("python", include_trace=True))
	assert embedding.calls == [["Python guide", "Mercury observations"], ["python"]]
	assert response.results[0].id == "python" and response.ranked
	assert response.metadata["backend"] == "External-Embedding"
	assert response.trace.returned_count == 2


async def test_empty_rerank_is_respected_and_bad_callbacks_fail():
	class Reranker:
		async def rerank(self, query, results, top_k):
			return []

	class Rewriter:
		async def rewrite(self, query, max_queries):
			return None

	index = ExternalEmbeddingKnowledgeIndex(KeywordEmbedding(), reranker=Reranker())
	await index.add_documents([KnowledgeDocument("doc", "python guide")])
	response = await index.search_with_trace(KnowledgeSearchRequest("python", include_trace=True))
	assert response.results == [] and response.trace.reranked
	index.query_rewriter = Rewriter()
	with pytest.raises(ProviderContractError, match="list of strings"):
		await index.search("python")


async def test_supplied_vectors_still_use_chosen_model_for_queries():
	embedding = RecordingEmbedding()
	index = ExternalEmbeddingKnowledgeIndex(embedding)
	index.set_documents([KnowledgeDocument("doc", "python")], [[0, 1, 0, 0, 0, 0, 1]])
	assert (await index.vector_search("python"))[0].id == "doc"
	assert embedding.calls == [["python"]]


@pytest.mark.parametrize("vectors", [[[]], [[float("nan")]], [[1.0], [1.0, 2.0]]])
async def test_invalid_vectors_preserve_existing_index(vectors):
	index = ExternalEmbeddingKnowledgeIndex(KeywordEmbedding())
	await index.add_documents([KnowledgeDocument("saved", "python guide")])
	documents = [KnowledgeDocument(str(i), "replacement") for i in range(len(vectors))]
	with pytest.raises(ProviderContractError):
		index.set_documents(documents, vectors)
	assert [doc.id for doc in await index.list_documents()] == ["saved"]
	assert (await index.search("python"))[0].id == "saved"


async def test_model_dimension_change_fails_instead_of_lexical_fallback():
	class ChangingModel(RecordingEmbedding):
		async def embed(self, texts):
			return [[1.0]] if self.calls else await super().embed(texts)

	index = ExternalEmbeddingKnowledgeIndex(ChangingModel())
	await index.add_documents([KnowledgeDocument("doc", "python guide")])
	with pytest.raises(ProviderContractError, match="dimensions"):
		await index.search("python")
	with pytest.raises(KeyError):
		index.set_document_embedding("missing", [1])

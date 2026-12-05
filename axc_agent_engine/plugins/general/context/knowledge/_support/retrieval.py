"""Storage-neutral hybrid retrieval. 与存储后端无关的混合检索。"""

from __future__ import annotations

import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any, Protocol, runtime_checkable

from axc_agent_engine.extensions.errors import InvalidArgumentError, ProviderContractError
from axc_agent_engine.plugin_support.bm25 import BM25Corpus, tokenize
from axc_agent_engine.plugin_support.common import string_array


@dataclass(frozen=True)
class KnowledgeDocument:
	"""A searchable document chunk. 可供检索的文档分块。"""

	id: str
	text: str
	source: str = ""
	metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class KnowledgeFilter:
	"""Storage-neutral filters; hosts supply authorization policy. 与存储无关的过滤器；授权策略由宿主提供。"""

	namespace: str = ""
	metadata: dict[str, Any] = field(default_factory=dict)
	source: str = ""
	source_prefix: str = ""
	allowed_acl_tags: list[str] = field(default_factory=list)

	def __post_init__(self) -> None:
		string_array(self.allowed_acl_tags, "allowed_acl_tags")

	def matches(self, document: KnowledgeDocument) -> bool:
		metadata = document.metadata or {}
		if self.namespace and str(metadata.get("namespace", "")) != self.namespace:
			return False
		if self.source and document.source != self.source and metadata.get("source") != self.source:
			return False
		if self.source_prefix and not str(document.source or metadata.get("source", "")).startswith(self.source_prefix):
			return False
		for key, expected in self.metadata.items():
			actual = metadata.get(key)
			if isinstance(expected, list):
				if actual not in expected and not (isinstance(actual, list) and set(actual) & set(expected)):
					return False
			elif actual != expected:
				return False
		if self.allowed_acl_tags:
			tags = metadata.get("acl_tags", [])
			string_array(tags, "document acl_tags")
			if tags and not set(tags) & set(self.allowed_acl_tags):
				return False
		return True


@dataclass(frozen=True)
class KnowledgeSearchRequest:
	"""Structured retrieval request used by stores, retrievers, and tools. 存储、检索服务及工具共用的请求结构。"""

	query: str
	top_k: int = 5
	candidate_k: int = 30
	filters: KnowledgeFilter | None = None
	min_score: float | None = None
	include_trace: bool = False


@dataclass(frozen=True)
class RetrievalTrace:
	"""Debug metadata for retrieval observability. 用于观察检索过程的调试元数据。"""

	query: str
	rewritten_queries: list[str] = field(default_factory=list)
	candidate_count: int = 0
	returned_count: int = 0
	filtered: bool = False
	reranked: bool = False

	def to_dict(self) -> dict[str, Any]:
		return {
			"query": self.query,
			"rewritten_queries": list(self.rewritten_queries),
			"candidate_count": self.candidate_count,
			"returned_count": self.returned_count,
			"filtered": self.filtered,
			"reranked": self.reranked,
		}


@dataclass(frozen=True)
class KnowledgeSearchResponse:
	"""Structured retrieval response with optional trace. 包含可选追踪信息的结构化检索结果。"""

	results: list[RetrievalResult]
	trace: RetrievalTrace | None = None
	ranked: bool = False
	metadata: dict[str, Any] = field(default_factory=dict)

	def to_dict(self) -> dict[str, Any]:
		data: dict[str, Any] = {"results": [result.to_dict() for result in self.results]}
		if self.trace:
			data["trace"] = self.trace.to_dict()
		data["ranked"] = self.ranked
		data["metadata"] = dict(self.metadata)
		return data


@dataclass(frozen=True)
class RetrievalResult:
	"""One retrieval hit. 一条检索命中记录。"""

	id: str
	text: str
	score: float
	retrieval: str
	source: str = ""
	metadata: dict[str, Any] = field(default_factory=dict)
	citation: dict[str, Any] = field(default_factory=dict)
	highlights: list[str] = field(default_factory=list)

	def to_dict(self) -> dict[str, Any]:
		data = {
			"id": self.id,
			"text": self.text,
			"score": round(self.score, 4),
			"retrieval": self.retrieval,
			"source": self.source,
			"metadata": dict(self.metadata),
		}
		if self.citation:
			data["citation"] = dict(self.citation)
		if self.highlights:
			data["highlights"] = list(self.highlights)
		if "chunk_id" in self.metadata:
			data["chunk_id"] = self.metadata["chunk_id"]
		return data


@runtime_checkable
class EmbeddingClient(Protocol):
	"""Embeds texts for vector retrieval. 为向量检索生成文本向量。"""

	async def embed(self, texts: list[str]) -> list[list[float]]: ...


@runtime_checkable
class Reranker(Protocol):
	"""Reranks retrieval candidates. 对候选检索结果重新排序。"""

	async def rerank(self, query: str, results: list[RetrievalResult], top_k: int) -> list[RetrievalResult]: ...


@runtime_checkable
class QueryRewriter(Protocol):
	"""Expands or rewrites a retrieval query before search. 检索前扩展或改写查询。"""

	async def rewrite(self, query: str, max_queries: int = 4) -> list[str]: ...


@runtime_checkable
class KnowledgeIndex(Protocol):
	"""One explicitly selected retrieval backend. 显式选择的单个检索后端。"""

	mode: str

	async def search_with_trace(self, request: KnowledgeSearchRequest) -> KnowledgeSearchResponse: ...


class ExternalEmbeddingKnowledgeIndex:
	"""Hybrid index using a required host-owned embedding client. 使用宿主必需提供的向量模型进行混合检索。"""

	mode = "External-Embedding"

	def __init__(
		self,
		embedding_client: EmbeddingClient,
		reranker: Reranker | None = None,
		query_rewriter: QueryRewriter | None = None,
	) -> None:
		if not callable(getattr(embedding_client, "embed", None)):
			raise TypeError("External-Embedding requires an embedding client with async embed(texts)")
		self.embedding_client = embedding_client
		self.reranker = reranker
		self.query_rewriter = query_rewriter
		self._documents: dict[str, KnowledgeDocument] = {}
		self._embeddings: dict[str, list[float]] = {}
		self._bm25 = BM25Index()

	def set_documents(self, documents: list[KnowledgeDocument], embeddings: list[list[float]]) -> None:
		"""Replace indexed documents without requiring async embedding calls. 替换索引文档，无需异步生成向量。"""
		if len(embeddings) != len(documents):
			raise InvalidArgumentError("embeddings must contain one vector per document")
		vectors = {doc.id: list(vector) for doc, vector in zip(documents, embeddings)}
		self._publish_index({doc.id: doc for doc in documents}, vectors)

	def set_document_embedding(self, doc_id: str, embedding: list[float]) -> None:
		"""Set or replace one document embedding. 设置或替换单个文档的向量。"""
		if doc_id not in self._documents:
			raise KeyError(doc_id)
		vectors = {**self._embeddings, doc_id: list(embedding)}
		_validate_vectors(list(vectors.values()))
		self._embeddings = vectors

	async def add_documents(
		self, documents: list[KnowledgeDocument], embeddings: list[list[float]] | None = None
	) -> None:
		await self.upsert_documents(documents, embeddings=embeddings)

	async def upsert_documents(
		self, documents: list[KnowledgeDocument], embeddings: list[list[float]] | None = None
	) -> None:
		if embeddings is not None and len(embeddings) != len(documents):
			raise InvalidArgumentError("embeddings must contain one vector per document")
		if embeddings is None and documents:
			embeddings = await self.embedding_client.embed([doc.text for doc in documents])
			if len(embeddings) != len(documents):
				raise ProviderContractError("Embedding client must return one vector per document")
		document_map = {**self._documents, **{doc.id: doc for doc in documents}}
		vectors = dict(self._embeddings)
		for doc in documents:
			vectors.pop(doc.id, None)
		if embeddings is not None:
			vectors.update({doc.id: list(vector) for doc, vector in zip(documents, embeddings)})
		self._publish_index(document_map, vectors)

	async def delete_documents(self, ids: list[str]) -> int:
		removed_ids = self._documents.keys() & set(ids)
		removed = len(removed_ids)
		if removed:
			self._publish_index(
				{key: value for key, value in self._documents.items() if key not in removed_ids},
				{key: value for key, value in self._embeddings.items() if key not in removed_ids},
			)
		return removed

	async def delete_by_filter(self, filters: KnowledgeFilter | dict[str, Any]) -> int:
		knowledge_filter = normalize_filter(filters)
		ids = [doc_id for doc_id, doc in self._documents.items() if knowledge_filter.matches(doc)]
		return await self.delete_documents(ids)

	async def list_documents(self) -> list[KnowledgeDocument]:
		return list(self._documents.values())

	async def bm25_search(
		self,
		query: str,
		top_k: int = 30,
		filters: KnowledgeFilter | dict[str, Any] | None = None,
	) -> list[RetrievalResult]:
		return self._bm25.search(query, top_k=top_k, filters=filters)

	async def vector_search(
		self,
		query: str,
		top_k: int = 30,
		filters: KnowledgeFilter | dict[str, Any] | None = None,
	) -> list[RetrievalResult]:
		return await self._vector_search(query, top_k, filters, (self._documents, self._embeddings))

	async def _vector_search(
		self,
		query: str,
		top_k: int,
		filters: KnowledgeFilter | dict[str, Any] | None,
		snapshot: tuple[dict[str, KnowledgeDocument], dict[str, list[float]]],
	) -> list[RetrievalResult]:
		documents, embeddings = snapshot
		if not documents:
			return []
		knowledge_filter = normalize_filter(filters)
		vectors = await self.embedding_client.embed([query])
		if len(vectors) != 1:
			raise ProviderContractError("Embedding client must return one vector per query")
		query_vector = vectors[0]
		_validate_vectors([query_vector, next(iter(embeddings.values()))])
		scored: list[tuple[float, KnowledgeDocument]] = []
		for doc_id, embedding in embeddings.items():
			doc = documents[doc_id]
			if not knowledge_filter.matches(doc):
				continue
			score = _cosine(query_vector, embedding)
			if score > 0:
				scored.append((score, doc))
		scored.sort(key=lambda item: item[0], reverse=True)
		return [_result_from_doc(doc, score, "vector", query) for score, doc in scored[:top_k]]

	async def search(
		self, request: KnowledgeSearchRequest | str, top_k: int = 5, candidate_k: int = 30
	) -> list[RetrievalResult]:
		return (await self.search_with_trace(request, top_k=top_k, candidate_k=candidate_k)).results

	async def search_with_trace(
		self,
		request: KnowledgeSearchRequest | str,
		top_k: int = 5,
		candidate_k: int = 30,
	) -> KnowledgeSearchResponse:
		req = normalize_search_request(request, top_k=top_k, candidate_k=candidate_k)
		retriever = HybridRetriever(
			self._bm25,
			vector_search=partial(self._vector_search, snapshot=(self._documents, self._embeddings)),
			reranker=self.reranker.rerank if self.reranker is not None else None,
			query_rewriter=self.query_rewriter.rewrite if self.query_rewriter is not None else None,
		)
		return await retriever.search_with_trace(req)

	def _publish_index(self, documents: dict[str, KnowledgeDocument], embeddings: dict[str, list[float]]) -> None:
		"""Build all derived state before publishing an update. 发布更新前完成全部派生状态构建。"""
		_validate_vectors(list(embeddings.values()))
		bm25 = BM25Index(list(documents.values()))
		self._documents, self._embeddings, self._bm25 = documents, embeddings, bm25


class BM25Index(BM25Corpus[KnowledgeDocument]):
	"""Small dependency-free BM25 index. 无外部依赖的内存 BM25 索引。"""

	def search(
		self,
		query: str,
		top_k: int = 30,
		filters: KnowledgeFilter | dict[str, Any] | None = None,
	) -> list[RetrievalResult]:
		matches = normalize_filter(filters).matches
		return [
			_result_from_doc(doc, score, "bm25", query) for score, doc in self.rank(tokenize(query), top_k, matches)
		]


class HybridRetriever:
	"""BM25 + vector + optional rerank retrieval pipeline. 集成 BM25、向量召回和可选重排的检索流程。"""

	def __init__(
		self,
		bm25: BM25Index,
		vector_search: Callable[[str, int, KnowledgeFilter | None], Awaitable[list[RetrievalResult]]],
		reranker: Callable[[str, list[RetrievalResult], int], Awaitable[list[RetrievalResult]]] | None = None,
		query_rewriter: Callable[[str, int], Awaitable[list[str]]] | None = None,
	) -> None:
		self.bm25 = bm25
		self.vector_search = vector_search
		self.reranker = reranker
		self.query_rewriter = query_rewriter

	async def search_with_trace(
		self,
		query: KnowledgeSearchRequest | str,
		top_k: int = 5,
		candidate_k: int = 30,
	) -> KnowledgeSearchResponse:
		request = normalize_search_request(query, top_k=top_k, candidate_k=candidate_k)
		queries = [request.query]
		if self.query_rewriter is not None:
			rewritten = await self.query_rewriter(request.query, 4)
			if not isinstance(rewritten, list) or any(not isinstance(item, str) for item in rewritten):
				raise ProviderContractError("Query rewriter must return a list of strings")
			queries = _dedupe_queries([request.query, *rewritten], 4)
		merged_inputs: list[list[RetrievalResult]] = []
		for current_query in queries:
			bm25 = self.bm25.search(current_query, top_k=request.candidate_k, filters=request.filters)
			vector = await self.vector_search(current_query, request.candidate_k, request.filters)
			merged_inputs.append(rrf_merge(bm25, vector, top_k=max(request.candidate_k, request.top_k)))
		merged = rrf_merge(*merged_inputs, top_k=max(request.candidate_k, request.top_k))
		candidate_count = len(merged)
		if request.min_score is not None:
			merged = [result for result in merged if result.score >= request.min_score]
		reranked = False
		if self.reranker is not None and merged:
			reranked_results = await self.reranker(request.query, merged, request.top_k)
			if not isinstance(reranked_results, list):
				raise ProviderContractError("Reranker must return a list of retrieval results")
			reranked = True
			merged = reranked_results
		results = merged[: request.top_k]
		trace = (
			RetrievalTrace(
				query=request.query,
				rewritten_queries=queries,
				candidate_count=candidate_count,
				returned_count=len(results),
				filtered=request.filters != KnowledgeFilter(),
				reranked=reranked,
			)
			if request.include_trace
			else None
		)
		return KnowledgeSearchResponse(
			results=results, trace=trace, ranked=True, metadata={"backend": "External-Embedding"}
		)


def rrf_merge(*ranked_lists: list[RetrievalResult], top_k: int = 10, k: int = 60) -> list[RetrievalResult]:
	"""Reciprocal rank fusion. 倒数排名融合。"""
	scores: dict[str, float] = {}
	items: dict[str, RetrievalResult] = {}
	retrievals: dict[str, set[str]] = {}
	for ranked in ranked_lists:
		for rank, item in enumerate(ranked):
			scores[item.id] = scores.get(item.id, 0.0) + 1.0 / (k + rank + 1)
			items[item.id] = item
			retrievals.setdefault(item.id, set()).add(item.retrieval)
	results = []
	for item_id, score in sorted(scores.items(), key=lambda pair: pair[1], reverse=True)[:top_k]:
		item = items[item_id]
		labels = retrievals.get(item_id, set())
		retrieval = "hybrid" if len(labels) > 1 or "vector" in labels else item.retrieval
		results.append(
			RetrievalResult(
				id=item.id,
				text=item.text,
				source=item.source,
				score=score,
				retrieval=retrieval,
				metadata=item.metadata,
				citation=item.citation,
				highlights=item.highlights,
			)
		)
	return results


def normalize_filter(filters: KnowledgeFilter | dict[str, Any] | None, namespace: str = "") -> KnowledgeFilter:
	if isinstance(filters, KnowledgeFilter):
		if namespace and not filters.namespace:
			return replace(filters, namespace=namespace)
		return filters
	if filters is None:
		return KnowledgeFilter(namespace=namespace)
	if not isinstance(filters, dict):
		raise TypeError("knowledge filters must be an object")
	metadata = filters.get("metadata", {})
	if not isinstance(metadata, dict):
		raise TypeError("knowledge filters.metadata must be an object")
	metadata = metadata.copy()
	tags = filters.get("allowed_acl_tags", filters.get("acl_tags", []))
	if not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags):
		raise TypeError("knowledge filters.allowed_acl_tags must be an array of strings")
	for key, item in filters.items():
		if key not in {"namespace", "source", "source_prefix", "acl_tags", "allowed_acl_tags", "metadata"}:
			metadata[key] = item
	return KnowledgeFilter(
		namespace=str(filters.get("namespace") or namespace or ""),
		source=str(filters.get("source") or ""),
		source_prefix=str(filters.get("source_prefix") or ""),
		allowed_acl_tags=tags,
		metadata=metadata,
	)


def normalize_search_request(
	request: KnowledgeSearchRequest | str,
	top_k: int = 5,
	candidate_k: int = 30,
) -> KnowledgeSearchRequest:
	if isinstance(request, KnowledgeSearchRequest):
		return request
	return KnowledgeSearchRequest(query=str(request), top_k=top_k, candidate_k=candidate_k)


def _result_from_doc(doc: KnowledgeDocument, score: float, retrieval: str, query: str) -> RetrievalResult:
	return RetrievalResult(
		id=doc.id,
		text=doc.text,
		source=doc.source,
		score=score,
		retrieval=retrieval,
		metadata=doc.metadata,
		citation=_citation_for(doc),
		highlights=_highlights(query, doc.text),
	)


def _citation_for(doc: KnowledgeDocument) -> dict[str, Any]:
	metadata = doc.metadata or {}
	citation = {
		"source": doc.source or metadata.get("source", ""),
		"chunk_id": metadata.get("chunk_id", doc.id),
	}
	for key in (
		"document_id",
		"title",
		"url",
		"page",
		"start_line",
		"end_line",
		"heading_path",
		"version",
		"updated_at",
	):
		if key in metadata and metadata[key] not in ("", None):
			citation[key] = metadata[key]
	return citation


def _highlights(query: str, text: str, max_items: int = 3, window: int = 80) -> list[str]:
	terms = [term for term in tokenize(query) if len(term) > 1]
	if not terms:
		return []
	text_lower = text.lower()
	highlights: list[str] = []
	for term in terms:
		idx = text_lower.find(term.lower())
		if idx < 0:
			continue
		start = max(0, idx - window // 2)
		end = min(len(text), idx + len(term) + window // 2)
		snippet = text[start:end].strip()
		if snippet and snippet not in highlights:
			highlights.append(snippet)
		if len(highlights) >= max_items:
			break
	return highlights


def _dedupe_queries(queries: list[str], max_queries: int) -> list[str]:
	seen: set[str] = set()
	output: list[str] = []
	for query in queries:
		cleaned = " ".join(str(query).strip().split())
		key = cleaned.lower()
		if not cleaned or key in seen:
			continue
		seen.add(key)
		output.append(cleaned)
		if len(output) >= max(1, max_queries):
			break
	return output


def _cosine(a: list[float], b: list[float]) -> float:
	if not a or not b or len(a) != len(b):
		return 0.0
	dot = sum(x * y for x, y in zip(a, b))
	norm_a = math.sqrt(sum(x * x for x in a))
	norm_b = math.sqrt(sum(y * y for y in b))
	if norm_a <= 0 or norm_b <= 0:
		return 0.0
	return dot / (norm_a * norm_b)


def _validate_vectors(vectors: list[list[float]]) -> None:
	"""Reject incompatible vectors before publishing or searching. 发布或检索前拒绝不兼容的向量。"""
	if not vectors:
		return
	dimensions = len(vectors[0])
	if not dimensions or any(len(vector) != dimensions for vector in vectors):
		raise ProviderContractError("Embedding vectors must have the same nonzero dimensions")
	if any(not math.isfinite(value) for vector in vectors for value in vector):
		raise ProviderContractError("Embedding vectors must contain finite numbers")

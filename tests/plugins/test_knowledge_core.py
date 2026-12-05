import pytest

from tests.knowledge import KeywordEmbedding

pytestmark = pytest.mark.usefixtures("auxiliary_services")

from axc_agent_engine.plugins.general.context.knowledge._support.retrieval import (
	BM25Index,
	HybridRetriever,
	_cosine,
	normalize_filter,
	normalize_search_request,
	rrf_merge,
	tokenize,
)
from axc_agent_engine.plugins.general.context.knowledge.host import (
	ExternalEmbeddingKnowledgeIndex,
	KnowledgeDocument,
	KnowledgeFilter,
	KnowledgeSearchRequest,
	LocalFileIngestionPipeline,
	PdfDocumentParser,
	RetrievalResult,
	SemanticChunker,
	SourceDocument,
	TextDocumentParser,
)
from axc_agent_engine.plugins.general.context.knowledge.plugin import _tool_filters


def test_semantic_chunker_preserves_heading_context():
	chunker = SemanticChunker(max_chunk_size=80, chunk_overlap=10)
	chunks = chunker.chunk_document("# API\n\nThis endpoint creates users. It validates input.", source="doc.md")
	assert chunks
	assert chunks[0].heading_path == "API"
	assert chunks[0].content_with_context.startswith("[API]")


def test_semantic_chunker_preamble_nested_and_fallback_split():
	chunker = SemanticChunker(max_chunk_size=128, chunk_overlap=8)
	content = "Intro paragraph before heading.\n\n# API\n\n" + ("Sentence one. " * 30) + "\n## Details\n\nSmall body"
	chunks = chunker.chunk_document(content, source="doc.md", title="Title")
	assert chunks[0].heading_path == "Title"
	assert any("API > Details" == chunk.heading_path for chunk in chunks)
	assert len(chunks) > 2
	assert all(chunk.to_dict()["metadata"]["source"] == "doc.md" for chunk in chunks)

	fallback = chunker.chunk_document("alpha beta gamma " * 40, source="plain.txt", title="Plain")
	assert fallback
	assert fallback[0].content_with_context.startswith("[Plain]")


def test_semantic_chunker_empty_and_recursive_split_edges():
	chunker = SemanticChunker(max_chunk_size=128, chunk_overlap=0)
	assert chunker.chunk_document("   ") == []
	assert chunker._recursive_split("x" * 20, [], max_size=5) == ["x" * 20]
	assert chunker._recursive_split("   ", [], max_size=5) == []


def test_bm25_returns_ranked_results():
	docs = [
		KnowledgeDocument(id="1", text="Python vector search and BM25 retrieval"),
		KnowledgeDocument(id="2", text="Cooking recipes and ingredients"),
	]
	results = BM25Index(docs).search("vector retrieval", top_k=2)
	assert results[0].id == "1"
	assert results[0].retrieval == "bm25"


def test_directory_scan_reports_unreadable_sources(tmp_path, monkeypatch):
	from axc_agent_engine.plugins.general.context.knowledge._support import ingestion

	blocked = tmp_path / "blocked"
	blocked.mkdir()
	(tmp_path / "available.txt").write_text("Available document", encoding="utf-8")
	scandir = ingestion.os.scandir

	def read_directory(path):
		if str(path) == str(blocked):
			raise PermissionError(13, "Permission denied", str(path))
		return scandir(path)

	monkeypatch.setattr(ingestion.os, "scandir", read_directory)
	result = LocalFileIngestionPipeline(workspace=str(tmp_path)).ingest(["."])
	assert len(result.documents) == 1
	assert len(result.errors) == 1
	assert str(blocked) in result.errors[0] and "Permission denied" in result.errors[0]


@pytest.mark.asyncio
async def test_in_memory_knowledge_index_hybrid_search_and_delete():
	store = ExternalEmbeddingKnowledgeIndex(embedding_client=KeywordEmbedding())
	await store.add_documents(
		[
			KnowledgeDocument(id="1", text="Python supports semantic chunking and vector retrieval"),
			KnowledgeDocument(id="2", text="Gardening notes about tomatoes"),
		]
	)
	results = await store.search("semantic vector retrieval", top_k=1)
	assert results[0].id == "1"
	assert results[0].retrieval == "hybrid"

	removed = await store.delete_documents(["1"])
	assert removed == 1
	assert [doc.id for doc in await store.list_documents()] == ["2"]


@pytest.mark.asyncio
async def test_knowledge_search_request_filters_trace_and_citations():
	store = ExternalEmbeddingKnowledgeIndex(embedding_client=KeywordEmbedding())
	await store.add_documents(
		[
			KnowledgeDocument(
				id="public",
				text="Password reset instructions for employees",
				source="docs/public.md",
				metadata={"namespace": "tenant-a", "chunk_id": 7, "acl_tags": ["employee"], "title": "Public"},
			),
			KnowledgeDocument(
				id="private",
				text="Password reset admin backdoor",
				source="docs/private.md",
				metadata={"namespace": "tenant-b", "chunk_id": 2, "acl_tags": ["admin"], "title": "Private"},
			),
		]
	)

	response = await store.search_with_trace(
		KnowledgeSearchRequest(
			query="password reset employees",
			top_k=3,
			filters=KnowledgeFilter(namespace="tenant-a", allowed_acl_tags=["employee"]),
			include_trace=True,
		)
	)

	assert [item.id for item in response.results] == ["public"]
	assert response.trace is not None
	assert response.trace.filtered is True
	assert response.results[0].citation["chunk_id"] == 7
	assert response.results[0].highlights


@pytest.mark.asyncio
async def test_retrieval_filter_vector_hybrid_and_helpers():
	docs = [
		KnowledgeDocument(
			id="1",
			text="alpha vector retrieval",
			source="docs/a.md",
			metadata={"namespace": "n", "tags": ["a"], "acl_tags": ["user"], "chunk_id": 0},
		),
		KnowledgeDocument(
			id="2",
			text="beta cooking",
			source="docs/b.md",
			metadata={"namespace": "n", "tags": ["b"], "acl_tags": ["admin"], "chunk_id": 1},
		),
	]
	assert KnowledgeFilter(
		namespace="n", source_prefix="docs/", metadata={"tags": ["a"]}, allowed_acl_tags=["user"]
	).matches(docs[0])
	assert not KnowledgeFilter(source="other").matches(docs[0])
	assert normalize_filter({"namespace": "n", "acl_tags": ["user"], "custom": "x"}).metadata["custom"] == "x"
	assert normalize_search_request("alpha", top_k=2).query == "alpha"

	store = ExternalEmbeddingKnowledgeIndex(embedding_client=KeywordEmbedding())
	assert await store.vector_search("none") == []
	await store.upsert_documents(docs)
	vector = await store.vector_search("alpha retrieval", top_k=1, filters={"namespace": "n"})
	assert vector and vector[0].retrieval == "vector"
	assert await store.delete_by_filter({"tags": ["b"]}) == 1
	assert len(await store.list_documents()) == 1

	async def vector_search(query, top_k, filters):
		return [
			RetrievalResult(
				id="1", text="alpha vector retrieval", score=0.9, retrieval="vector", metadata={"chunk_id": 0}
			)
		]

	async def reranker(query, results, top_k):
		return []

	async def bad_rewriter(query, max_queries):
		raise RuntimeError("rewrite failed")

	retriever = HybridRetriever(
		BM25Index(docs), vector_search=vector_search, reranker=reranker, query_rewriter=bad_rewriter
	)
	with pytest.raises(RuntimeError, match="rewrite failed"):
		await retriever.search_with_trace(
			KnowledgeSearchRequest("alpha retrieval", top_k=1, candidate_k=2, include_trace=True)
		)
	retriever = HybridRetriever(BM25Index(docs), vector_search=vector_search, reranker=reranker)
	response = await retriever.search_with_trace(
		KnowledgeSearchRequest("alpha retrieval", top_k=1, candidate_k=2, include_trace=True)
	)
	assert response.results == []
	assert response.trace.reranked
	assert response.trace.candidate_count >= 1

	merged = rrf_merge(
		[RetrievalResult(id="1", text="a", score=1, retrieval="bm25")],
		[RetrievalResult(id="1", text="a", score=1, retrieval="vector")],
		top_k=1,
	)
	assert merged[0].retrieval == "hybrid"
	assert BM25Index([]).search("alpha") == []
	assert tokenize("中文abc_1 42")
	assert _cosine([], []) == 0.0
	assert _cosine([1], [1, 2]) == 0.0
	assert _cosine([0], [0]) == 0.0


def test_local_file_ingestion_pipeline_builds_stable_documents(tmp_path):
	doc = tmp_path / "guide.md"
	doc.write_text("# Guide\n\nSemantic search setup.", encoding="utf-8")
	pipeline = LocalFileIngestionPipeline(workspace=str(tmp_path), namespace="tenant-a")

	result = pipeline.ingest(["guide.md"])

	assert not result.errors
	assert len(result.documents) == 1
	assert result.documents[0].metadata["namespace"] == "tenant-a"
	assert result.documents[0].metadata["heading_path"] == "Guide"


def test_local_file_ingestion_pipeline_directory_errors_and_parser_failures(tmp_path):
	class ExplodingParser:
		def supports(self, path):
			return path.endswith(".boom")

		def parse(self, path):
			raise RuntimeError("cannot parse")

	class EmptyParser:
		def supports(self, path):
			return path.endswith(".empty")

		def parse(self, path):
			return SourceDocument(id=path, text="   ", source=path)

	(tmp_path / "a.txt").write_text("hello world", encoding="utf-8")
	(tmp_path / "skip.bin").write_text("ignored", encoding="utf-8")
	(tmp_path / "bad.boom").write_text("bad", encoding="utf-8")
	(tmp_path / "blank.empty").write_text("", encoding="utf-8")
	pipeline = LocalFileIngestionPipeline(
		workspace=str(tmp_path),
		namespace="ns",
		default_metadata={"tenant": "t"},
		parsers=[ExplodingParser(), EmptyParser(), TextDocumentParser()],
	)

	result = pipeline.ingest([".", "../outside"])

	assert [doc.metadata["tenant"] for doc in result.documents] == ["t"]
	assert result.sources == [str(tmp_path / "a.txt")]
	assert any("cannot parse" in error for error in result.errors)
	assert any("outside workspace" in error for error in result.errors)


def test_text_and_pdf_parsers(tmp_path, monkeypatch):
	text_path = tmp_path / "doc.md"
	text_path.write_text("content", encoding="utf-8")
	text_parser = TextDocumentParser()
	assert text_parser.supports(str(text_path))
	parsed = text_parser.parse(str(text_path))
	assert parsed.text == "content"
	assert parsed.metadata["title"] == "doc.md"

	pdf = PdfDocumentParser()
	assert pdf.supports("x.pdf")
	monkeypatch.setitem(__import__("sys").modules, "fitz", None)
	with pytest.raises(RuntimeError, match="Install PyMuPDF") as failure:
		pdf.parse("x.pdf")
	assert isinstance(failure.value.__cause__, ImportError)


def test_shared_bm25_ranking_filters_before_limit_and_rebuilds_cleanly():
	from axc_agent_engine.plugins.general.context.memory._support.retrieval import BM25Index as MemoryIndex
	from axc_agent_engine.plugins.general.context.memory._support.retrieval import MemoryDocument

	knowledge = BM25Index(
		[
			KnowledgeDocument("a", "中文 API_42", source="private"),
			KnowledgeDocument("b", "中文 API_42", source="public"),
			KnowledgeDocument("c", ""),
		]
	)
	memory = MemoryIndex([MemoryDocument(doc.id, doc.text) for doc in knowledge.documents])
	for index in [knowledge, memory]:
		assert [hit.id for hit in index.search("中文 api_42")] == ["a", "b"]
	assert [hit.id for hit in knowledge.search("中文", top_k=1, filters=KnowledgeFilter(source="public"))] == ["b"]
	assert [hit.score for hit in knowledge.search("文")] == [hit.score for hit in memory.search("文")]
	for index in [knowledge, memory]:
		index.build([])
		assert index.search("中文") == []


@pytest.mark.parametrize("bad", ["admin,user", "", ["valid", 1], {"admin": True}])
def test_filters_require_explicit_acl_list(bad):
	with pytest.raises(TypeError, match="allowed_acl_tags must be an array of strings"):
		_tool_filters({"allowed_acl_tags": bad})


async def test_index_filters_and_host_supplied_embeddings():
	store = ExternalEmbeddingKnowledgeIndex(embedding_client=KeywordEmbedding())
	doc = KnowledgeDocument("1", "alpha", source="docs/a", metadata={"category": ["public"], "acl_tags": ["reader"]})
	embedding = (await KeywordEmbedding().embed(["alpha"]))[0]
	store.set_documents([doc], [embedding])
	assert [r.id for r in await store.vector_search("alpha")] == ["1"]
	store.set_document_embedding("1", embedding)
	await store.add_documents([KnowledgeDocument("2", "beta")], embeddings=[embedding])
	assert [r.id for r in await store.bm25_search("beta")] == ["2"]
	assert await store.bm25_search("alpha", filters={"source_prefix": "private/"}) == []
	assert await store.vector_search("alpha", filters={"category": ["secret"]}) == []
	assert not KnowledgeFilter(allowed_acl_tags=["writer"]).matches(doc)
	with pytest.raises(TypeError, match="document acl_tags"):
		KnowledgeFilter(allowed_acl_tags=["reader"]).matches(
			KnowledgeDocument("3", "bad", metadata={"acl_tags": "reader"})
		)
	with pytest.raises(TypeError, match="metadata"):
		normalize_filter({"metadata": []})
	store.set_documents([], [])
	assert await store.vector_search("alpha") == []


@pytest.mark.parametrize("separator", [" ", "。", "，", "; "])
@pytest.mark.parametrize("overlap", [0, 16])
def test_ingested_chunks_preserve_source_spans(tmp_path, separator, overlap):
	content = separator.join(f"原文word{index:03d}" for index in range(80))
	path = tmp_path / "source.txt"
	path.write_text(content, encoding="utf-8")
	chunker = SemanticChunker(max_chunk_size=128, chunk_overlap=overlap)
	chunks = chunker.chunk_document(content, source=str(path), title=path.name)
	result = LocalFileIngestionPipeline(chunker=chunker, workspace=str(tmp_path)).ingest([path.name])
	assert not result.errors and len(chunks) > 1
	assert [doc.text for doc in result.documents] == [chunk.content_with_context for chunk in chunks]
	covered = set()
	for chunk in chunks:
		start = content.index(chunk.content)
		covered.update(range(start, start + len(chunk.content)))
	assert all(index in covered for index, character in enumerate(content) if not character.isspace())
	assert path.read_text(encoding="utf-8") == content


def test_directory_ingestion_rejects_symlink_outside_workspace(tmp_path):
	workspace = tmp_path / "workspace"
	workspace.mkdir()
	outside = tmp_path / "outside.txt"
	outside.write_text("outside secret", encoding="utf-8")
	(workspace / "linked.txt").symlink_to(outside)
	(workspace / "local.txt").write_text("local content", encoding="utf-8")
	result = LocalFileIngestionPipeline(workspace=str(workspace)).ingest(["."])
	assert len(result.errors) == 1 and "outside workspace" in result.errors[0]
	assert result.sources == [str(workspace / "local.txt")]
	assert len(result.documents) == 1 and "outside secret" not in result.documents[0].text
	assert outside.read_text(encoding="utf-8") == "outside secret"


def test_ingestion_reports_source_disappearing_before_metadata(tmp_path, monkeypatch):
	from axc_agent_engine.plugins.general.context.knowledge._support import ingestion

	path = tmp_path / "removed.txt"
	path.write_text("readable before metadata", encoding="utf-8")
	metadata = ingestion._base_metadata

	def disappear(source):
		path.unlink()
		return metadata(source)

	monkeypatch.setattr(ingestion, "_base_metadata", disappear)
	result = LocalFileIngestionPipeline(workspace=str(tmp_path)).ingest([path.name])
	assert not result.documents and not result.sources
	assert len(result.errors) == 1 and path.name in result.errors[0]

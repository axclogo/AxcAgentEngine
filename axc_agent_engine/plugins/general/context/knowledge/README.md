# knowledge

[中文](README.zh-CN.md)

## Purpose

Retrieve host-mounted knowledge using filtering, hybrid search and optional reranking.

## Registration and configuration

```python
from axc_agent_engine.host import PluginRegistry, KnowledgePlugin

registry = PluginRegistry()
registry.register_plugin(KnowledgePlugin)
```

```yaml
plugins:
  knowledge:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `sources` | `[]` | Sources |
| `chunk_size` | `512` | Chunk size |
| `chunk_overlap` | `50` | Chunk overlap |
| `namespace` | `""` | Namespace |
| `filters` | `{}` | Filters |
| `candidate_k` | `30` | Candidate K |
| `include_trace` | `false` | Include trace |
| `metadata` | `{}` | Metadata |
| `rerank` | `{}` | Rerank |
| `query_rewrite` | `{}` | Query rewrite |

## Tools and dependencies

Declared tools: `knowledge_search`, plus `knowledge_read` when the mounted index supports reading

The `behavior` entrypoint declares no hard plugin dependencies. Required runtime interfaces, if any, come from [manifest.json](manifest.json) and are checked before Agent initialization; host resources are injected separately.

Provide configured local `sources` or mount a retrieval source through `await template.instantiate(models=..., mounts=...)`: `knowledge.index`, `knowledge.documents`, or `knowledge.vector_store`. A vector store also requires `knowledge.embedding`; `knowledge.reranker` is an optional host reranker. Empty configuration without a source fails. Local document indexing is the explicitly selected local path, not a replacement for a failed mounted resource; host resource failures propagate.

Configured query rewriting and LLM reranking use `AgentModels.utility` (or its explicit default-model selection). Models and retrieval callbacks with empty caches remain valid injected objects; only `None` means absent.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

The behavior entrypoint requires `runtime.auxiliary_model` (`AUXILIARY_MODEL`), including configurations that currently use only local data. The host must mount a model service provider before initializing the Agent behavior; the manifest does not choose a model or provider.

## Host ingestion and query API

Import knowledge-specific host capabilities from `axc_agent_engine.plugins.general.context.knowledge.host`. Register `KnowledgePlugin` through the main `axc_agent_engine.host` facade. `_support` is implementation code, not a host import path.

| Host capability | Public types |
| --- | --- |
| Local ingestion | `LocalFileIngestionPipeline`, `SemanticChunker`, `Chunk`, `SourceDocument`, `IngestionResult`, `DocumentParser`, `TextDocumentParser`, `PdfDocumentParser` |
| Index and query | `InMemoryKnowledgeIndexStore`, `KnowledgeIndexStore`, `KnowledgeDocument`, `KnowledgeFilter`, `KnowledgeSearchRequest`, `KnowledgeSearchResponse`, `RetrievalResult`, `RetrievalTrace` |
| Injected retrieval resources | `EmbeddingClient`, `HashEmbeddingClient`, `Reranker`, `QueryRewriter` |
| WenSuo directory knowledge base | `WenSuoKnowledgeIndex` |

Use the shared `VectorStore` and `VectorSearchMatch` contracts from the main `axc_agent_engine.host` facade for `knowledge.vector_store`.

```python
from axc_agent_engine.plugins.general.context.knowledge.host import (
	HashEmbeddingClient,
	InMemoryKnowledgeIndexStore,
	KnowledgeSearchRequest,
	LocalFileIngestionPipeline,
	SemanticChunker,
)

pipeline = LocalFileIngestionPipeline(chunker=SemanticChunker(), workspace="./knowledge")
result = pipeline.ingest(["guide.md"])
if result.errors:
	raise RuntimeError("; ".join(result.errors))
index = InMemoryKnowledgeIndexStore(embedding_client=HashEmbeddingClient())
await index.add_documents(result.documents)
response = await index.search_with_trace(KnowledgeSearchRequest("installation", include_trace=True))
agent = await template.instantiate(models=models, mounts={"knowledge.index": index})
```

`ingest` returns documents, loaded source paths and per-source errors; empty files are omitted. Explicit files without a matching parser produce errors; directory scans select supported file extensions. The optional PDF parser requires the separately installed `PyMuPDF` package and raises an installation error when it is unavailable. The pipeline records this error, and Agent initialization rejects any source errors. `SemanticChunker.chunk_document` preserves heading context. `HashEmbeddingClient` is deterministic local hashing, not a semantic model or an implicit fallback.

The in-memory index supports `add_documents`/`upsert_documents`, `delete_documents`/`delete_by_filter`, `list_documents`, `bm25_search`, `vector_search`, `search` and `search_with_trace`. Searches return empty results when nothing matches; embedding, reranker and query-rewriter errors propagate. The host owns mounted resources and any external clients. Host shutdown does not close them. Directly managing an index does not require an Agent or a model; LLM-backed policies remain internal plugin behavior, not another host API.

### Method contracts

These are local building blocks. The host selects sources, authorization filters, persistence and external clients; the plugin decides retrieval behavior. Dataclasses hold typed data without a general runtime validation layer. Protocols describe host implementations; their failures propagate.

| Construction or method | Return / failure | Effect |
| --- | --- | --- |
| `SemanticChunker(max_chunk_size=2000, chunk_overlap=200)` | Chunker; arguments use `int`, then clamp size to at least 128 and overlap to at least 0; invalid conversions propagate | Stores splitting settings |
| `chunk_document(content, source="", title="")` | `list[Chunk]`, empty for blank text | Computes chunks and content hashes; no IO |
| `TextDocumentParser()` / `PdfDocumentParser()` | Parser instance; no files opened | None |
| `supports(path)` on either parser or `DocumentParser` | `bool` based on extension in built-in parsers | No file reads |
| `TextDocumentParser.parse(path)` | `SourceDocument`; file/UTF-8 errors propagate | Reads UTF-8 text and file metadata |
| `PdfDocumentParser.parse(path)` | `SourceDocument`; missing PyMuPDF: `RuntimeError` with `ImportError` cause; parser/file errors propagate | Reads pages and always closes the opened PDF |
| `DocumentParser.parse(path)` | Host protocol: `SourceDocument` or `None` when no document is produced | Host-defined source reads |
| `LocalFileIngestionPipeline(chunker=None, parsers=None, workspace="", namespace="", default_metadata=None)` | Pipeline; `None` chooses built-in chunker/parsers, an explicit empty parser list stays empty | Retains injected parser/chunker references, copies default metadata |
| `ingest(sources)` | `IngestionResult`; missing/outside-workspace sources, unmatched explicit files and parser `OSError`/`ValueError`/`RuntimeError` become `errors`; other errors propagate | Traverses files, parses and hashes; does not write an index |
| `HashEmbeddingClient(dimensions=256)` / `await embed(texts)` | Client / `list[list[float]]`; minimum dimension is 8; callers supply integer dimensions and string texts | Local deterministic computation only |
| `EmbeddingClient.embed(texts)` | Host async protocol returning vectors | May invoke the host's external embedding service |
| `Reranker.rerank(query, results, top_k)` | Host async protocol returning `list[RetrievalResult]` | Host-defined ranking |
| `QueryRewriter.rewrite(query, max_queries=4)` | Host async protocol returning `list[str]` | Host-defined query generation |

`InMemoryKnowledgeIndexStore(embedding_client=None, reranker=None, query_rewriter=None)` constructs an empty local index without IO. It implements `KnowledgeIndexStore`; injected callbacks are borrowed. The following index operations share the same host protocols where declared.

| Method | Return / failure | Effect |
| --- | --- | --- |
| `set_documents(documents, embeddings=None)` | `None`; mismatched vector count: `InvalidArgumentError` | Replaces documents/vectors and rebuilds BM25; publishes only after successful construction, no embedding call |
| `set_document_embedding(doc_id, embedding)` | `None`; unknown ID leaves state unchanged | Replaces an existing document's vector |
| `await add_documents(documents, embeddings=None)` / `upsert_documents(...)` | `None`; supplied vector count mismatch: `InvalidArgumentError`; embedding result count mismatch: `ProviderContractError`; callback errors propagate | Builds updated documents/vectors/BM25 before publishing; failure preserves the previous index |
| `await delete_documents(ids)` / `delete_by_filter(filters)` | Number removed; malformed filters raise `TypeError` | Deletes matching documents/vectors and rebuilds BM25 |
| `await list_documents()` | `list[KnowledgeDocument]` | Returns a new list containing stored document objects; no deep copy |
| `await bm25_search(query, top_k=30, filters=None)` | `list[RetrievalResult]`; invalid filters/tags raise `TypeError` | Local ranking; no mutation |
| `await vector_search(query, top_k=30, filters=None)` | `list[RetrievalResult]`; empty index returns []; otherwise missing embedding client: `MissingServiceError`; wrong response count: `ProviderContractError`; callback errors propagate | Calls the explicitly injected embedding client; no hash substitution or document mutation |
| `await search(request, top_k=5, candidate_k=30)` / `search_with_trace(...)` | Result list / `KnowledgeSearchResponse`; callbacks/filter errors and vector-search failures propagate | May call embedding, rewriter and reranker; no document writes |

Pass `KnowledgeSearchRequest` to specify filters, score cutoff or tracing; its fields take precedence over the separate top_k/candidate_k arguments. Supplied document/vector lists must align; a mismatch fails before publication, as does an embedding response with the wrong count. This does not add dimension/value schema validation. Replacement and upsert build their complete next index before publishing; failures leave documents, vectors and BM25 consistent with the last successful update. Updating a document without a new vector removes its previous vector. Ordinary BM25 search needs no embedding client, while vector search requires one explicitly; use `HashEmbeddingClient` only when the host intentionally chooses local hashing.

| Data object | Fields and public methods | Effect / failure |
| --- | --- | --- |
| `Chunk` | content, content_with_context, source, heading_path, chunk_index, content_hash, metadata; `to_dict()` returns a dictionary | Serialization only; copies metadata |
| `SourceDocument` / `IngestionResult` | id/text/source/metadata; documents/sources/errors respectively | Data containers; no reads or writes |
| `KnowledgeDocument` | id, text, source, metadata | Searchable data; no storage ownership |
| `KnowledgeFilter` | namespace, metadata, source, source_prefix, allowed_acl_tags; `matches(document) -> bool` | Constructor/matching validate tag lists as strings (`TypeError`); metadata/namespace/source filtering does not authorize access |
| `KnowledgeSearchRequest` | query, top_k=5, candidate_k=30, filters=None, min_score=None, include_trace=False | None means no explicit cutoff; request only, no automatic search |
| `RetrievalResult` | id/text/score/retrieval, optional source/metadata/citation/highlights; `to_dict()` | Returns a dictionary, rounds displayed score to four decimal places |
| `RetrievalTrace` | query, rewritten_queries, candidate_count, returned_count, filtered, reranked; `to_dict()` | Returns trace data; does not trigger retrieval |
| `KnowledgeSearchResponse` | results, trace=None, ranked=False, metadata={}; `to_dict()` | Serializes results, optional trace, ranked and metadata |

## Resource selection and responsibilities

| Input | Resource | Configuration owner |
| --- | --- | --- |
| Persistent, changing document directory | WenSuo mounted as `knowledge.index` | WenSuo owns paths, parsing, chunking, indexing, retrieval and internal reranking; the Agent selects candidate_k, search filters and include_trace |
| Host-provided in-memory documents or business index | `knowledge.documents` or a custom `knowledge.index` | Existing resource contracts; no WenSuo dependency required |
| Documents imported directly by the plugin | `sources` | Plugin chunk_size, chunk_overlap and metadata control ingestion; query_rewrite and rerank control its own index |

Choose one ingestion path per document collection. Do not duplicate WenSuo documents through sources or mounted documents. Configure WenSuo models and ranking in its own configuration, rather than duplicating them in Agent YAML. Existing in-memory index and host vector-resource APIs retain their separate uses and remain available.

## Persistent WenSuo directory backend

Install `axc-agent-engine[knowledge]`, requiring `axc-wensuo>=0.3.0,<0.4`. [WenSuo 0.3.0](https://pypi.org/project/axc-wensuo/0.3.0/) is available on PyPI; no local WenSuo checkout is needed. When developing this engine, install `python -m pip install -e '.[knowledge]'` from the repository root. Ordinary host/plugin imports do not load WenSuo or ONNX. The host prepares optional PDF/Office dependencies and model assets according to WenSuo's guide.

```python
from axc_wensuo import KnowledgeBase
from axc_agent_engine.plugins.general.context.knowledge.host import WenSuoKnowledgeIndex

async with WenSuoKnowledgeIndex(lambda: KnowledgeBase("/data/authorized-docs")) as index:
	try:
		agent = await template.instantiate(models=models, mounts={"knowledge.index": index})
		answer = await agent.run("Find deployment instructions and cite their source locations.")
	finally:
		await host.close()
```

Here host, template and models are already assembled. Enable knowledge and an execution strategy, and authorize `knowledge_read`. Do not also configure sources for the same documents. See the runnable [example](../../../../../examples/03_rag_agent/run_wensuo.py). The factory must create a new KnowledgeBase when invoked, not return an instance created on another thread. The adapter owns the returned resource; the host owns and closes the adapter.

| API | Return and failure | Effects and ownership |
| --- | --- | --- |
| `WenSuoKnowledgeIndex(factory, *, max_pending=8)` | Non-callable factory: TypeError; non-positive/non-integer capacity: ValueError; requires a running event loop | Creates a single-worker executor; the first operation invokes the factory there. Capacity includes running and submitted queued queries |
| `await search_with_trace(request, top_k=5, candidate_k=30)` | KnowledgeSearchResponse; request object or string; object fields take precedence; SDK and factory errors propagate | Strict synchronization, retrieval and conversion run on the resource's creating thread; derived index/parse/vector caches may change, gaps are not recorded |
| `await search(request, top_k=5, candidate_k=30)` | list[RetrievalResult], [] on no match | Same query; use search_with_trace to retain response-level state |
| `await aclose()` / async context exit | Reports background query/cleanup failures as an exception group | Rejects new queries, joins submitted work, closes the resource on its thread, then joins the executor. Cancelling a close waiter does not cancel cleanup. A resource close failure retains its thread for an aclose retry |
| Async context entry / subsequent operations | RuntimeError on a different event loop or after close | Host/Agent shutdown does not close the mounted index; close the Host before the index |

Cancelling while waiting for capacity submits no query. Cancelling after submission only ends the wait; background synchronization/retrieval may continue and write the derived index. Await aclose before ending the event loop; detached failures are reported there. Thread computation is not forcibly interrupted. This file-backed resource offers search and reading methods, not the document CRUD KnowledgeIndexStore protocol. Search and reading share the same capacity, cancellation handling and shutdown queue. Use WenSuo's public SDK for synchronization and rebuild management.

Every query uses strict=True, record_gaps=False and missing_scope="filtered". Parse failures and lock conflicts raise instead of returning partial or stale success. Strict queries hold the writer lock through synchronization and retrieval. This adapter serializes one instance's requests; conflicts with other writers still fail. The knowledge_search read-only declaration means source documents are not modified; derived index/cache writes remain possible.

Filter mapping: namespace → WenSuo scope, source → exact doc_id, source_prefix → path prefix. Sources are relative to the knowledge root. Nonempty arbitrary metadata or allowed_acl_tags raise ValueError: they have no equivalent contract and are never silently ignored or treated as ordinary tags. Bind the factory to an authorized document directory; model-supplied filters are not authorization. Hosts needing richer access control supply their own conforming retrieval resource.

candidate_k maps to request-level candidates; include_trace enables diagnostics. Omitted min_score passes None, allowing WenSuo's configured rerank cutoff. Explicit zero remains a probability threshold and fails without reranking. Fusion scores are not probabilities. Plugin query_rewrite/rerank/knowledge.embedding options apply to plugin-built indexes; WenSuo uses its host configuration without a second plugin rerank.

WenSuo returns ranked=True: a sole source preserves backend order, and the backend owns threshold application. Multiple sources use RRF over their rankings; final score is the fusion score. Per-hit metadata retains backend_rank and backend_score. Ordinary ranked=False responses still use score sorting and filtering.

Response metadata retains backend, stale, sync_status, score_kind, missing_identifiers, query, schema_version and optional diagnostics, including on empty results. The tool's sources array carries this metadata independently of optional trace. Model-visible text includes synchronization state, missing identifiers, score kind and citations. Citations retain document/chunk IDs, heading paths, location and doc_sha256. Truncation is explicit; locations describe the full source span. Use the version-bound reading interface below for subsequent source checks. The model sees document titles and compact synchronization state; full diagnostics stay in the structured sources payload. Numeric hit scores are displayed only with include_trace.

## Source reading and pagination

A mounted `knowledge.index` may expose async `read_document(document_id, *, expected_sha256, section=None, offset=0, max_chars=20000)`. WenSuoKnowledgeIndex implements this method; other host indexes may implement the same contract without changing existing search-only resources. The plugin registers the `knowledge_read` tool only when this method exists, using the existing `knowledge_read` capability and mount. A non-callable method fails initialization.

| Parameter/result | Contract |
| --- | --- |
| document_id / expected_sha256 | Required nonempty strings copied from citation document_id / doc_sha256; version changes must raise |
| section | None reads the full document; an explicit nonempty `Parent > Child` path reads that section |
| offset / max_chars | Character offset within the full document or selected section, default 0; page size defaults to and is limited to 20000, minimum 1; integers only, not booleans |
| Result dictionary | document_id, title, namespace, doc_sha256, section, text, offset, next_offset; None next_offset marks completion, otherwise continue with the same document, hash and section |
| None result | Indexed document, source file or section is missing; the tool returns an explicit error asking for a new search |
| Exceptions | WenSuo adapter rejects invalid parameters with ValueError and wrong-loop/closed operations with RuntimeError; version, parsing, factory and SDK errors propagate without substituting updated content |

Search hits from a readable backend with document ID/hash receive `metadata.readable=true` and a continuation hint; unrelated mixed-source hits are not advertised as readable. With index constructed as above:

```python
hit = (await index.search("deployment steps"))[0]
citation = hit.citation
page = await index.read_document(
	citation["document_id"],
	expected_sha256=citation["doc_sha256"],
	max_chars=2000,
)
if page is not None and page["next_offset"] is not None:
	page = await index.read_document(
		citation["document_id"],
		expected_sha256=citation["doc_sha256"],
		offset=page["next_offset"],
		max_chars=2000,
	)
```

WenSuo reads use the indexed document catalog and parse/verify the current source without rescanning the directory. Search first to synchronize new files; persisted catalogs can be read after reopening. This is not historical version storage or a guarantee against parse-cache writes. Search filters limit retrieval only; the host-authorized resource root or custom reader controls reading access.

Short WenSuo chunks can merge multiple sections, so heading_path need not cover the whole hit. Omit section by default and specify one only when deliberately reading that section. Citation locations retain the backend's complete source range. Pagination offsets are relative to the full document or selected section, not source line/page numbers.

Tests: tests/plugins/test_knowledge_ranking.py, tests/plugins/test_wensuo.py and tests/acceptance/test_wensuo_knowledge.py and tests/acceptance/test_knowledge_reading.py. WenSuo tests require the knowledge extra; dependency skips are not acceptance. They exercise real SQLite, public Agent composition, failure recovery, updates/deletion, cancellation, close and reopening. Deterministic model responses do not establish live reasoning quality.

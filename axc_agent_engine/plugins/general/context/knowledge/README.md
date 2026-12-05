# knowledge

[中文](README.zh-CN.md)

## Purpose and modes

The plugin exposes two explicit retrieval modes through one host-owned `knowledge.index` resource:

| `mode` | Backend | Model selection |
| --- | --- | --- |
| `WenSuo-BGE` (default) | `WenSuoKnowledgeIndex`: persistent directory indexing, lexical + BGE fusion, citations and version-bound reading | WenSuo's built-in BGE; `dense.enabled` must be true |
| `External-Embedding` | `ExternalEmbeddingKnowledgeIndex`: in-memory BM25 + vector fusion, metadata filters and optional host callbacks | The host supplies its chosen async `EmbeddingClient`; local or remote models are supported |

External models are used by the external index for both document and query embeddings. They are not passed into WenSuo's internal BGE engine. The plugin never creates network clients or manages credentials. The mode must match the mounted index's `mode`; missing resources, mismatches, unknown configuration and obsolete mounts fail explicitly. No implicit lexical-only or hash-vector fallback exists.

## Registration and configuration

```python
from axc_agent_engine.host import KnowledgePlugin, PluginRegistry

registry = PluginRegistry()
registry.register_plugin(KnowledgePlugin)
```

```yaml
plugins:
  knowledge:
    enabled: true
    mode: WenSuo-BGE
    candidate_k: 30
    include_trace: false
```

| Option | Default | Meaning |
| --- | --- | --- |
| `mode` | `WenSuo-BGE` | One of the two modes above |
| `namespace` | `""` | Default search scope |
| `filters` | `{}` | Default source/metadata filters, subject to backend support |
| `candidate_k` | `30` | Candidate count, positive integer |
| `include_trace` | `false` | Include retrieval trace and display scores |

The [manifest.json](manifest.json) declares no plugin or runtime service dependencies. Register an execution strategy separately. `knowledge_search` and optional `knowledge_read` use capability `knowledge_read`. Only `knowledge.index` is mounted; ingestion, embedding clients and optional callbacks are configured when constructing that index. The plugin does not inject unsolicited search context.

## External embedding integration

Import public contracts from `axc_agent_engine.plugins.general.context.knowledge.host`; `_support` is private.

```python
from axc_agent_engine.plugins.general.context.knowledge.host import (
	ExternalEmbeddingKnowledgeIndex,
	LocalFileIngestionPipeline,
)

# embedding_client is the host's adapter implementing async embed(texts).
# embedding_client 是宿主实现 async embed(texts) 的模型适配器。
index = ExternalEmbeddingKnowledgeIndex(embedding_client)
ingested = LocalFileIngestionPipeline(workspace="/data/docs").ingest(["."])
if ingested.errors:
	raise RuntimeError("; ".join(ingested.errors))
await index.add_documents(ingested.documents)
agent = await template.instantiate(
	models=models,
	mounts={"knowledge.index": index},
	overrides={"plugins.knowledge.mode": "External-Embedding"},
)
```

The host owns model/API-key configuration, adapters and persistence. `EmbeddingClient.embed(texts)` returns one finite, nonempty, equal-dimensional vector per input. Document vectors and query vectors must use the same model and dimension. Changing models requires rebuilding document vectors. Precomputed vectors can be supplied explicitly. The reference index is in memory with linear vector search; it is not a persistent vector database. A host needing its own store can implement `KnowledgeIndex`: declare `mode="External-Embedding"` and async `search_with_trace(request) -> KnowledgeSearchResponse`. Dictionary responses and method-name compatibility are not supported.

`ExternalEmbeddingKnowledgeIndex(embedding_client, reranker=None, query_rewriter=None)` borrows all callbacks. Optional `QueryRewriter.rewrite(query, max_queries=4)` returns query strings; the original query remains included. Optional `Reranker.rerank(query, results, top_k)` returns the final result list, including an intentional empty list. Callback errors and invalid return types propagate. Both BM25 and vectors apply filters before limiting; reciprocal-rank fusion merges candidates. `min_score` filters fusion scores before optional reranking, not semantic probabilities. Source/namespace/ACL-tag filters are retrieval controls, not authorization.

| Index method | Contract |
| --- | --- |
| `set_documents(documents, embeddings)` | Replace the complete index with aligned vectors; count mismatch raises `InvalidArgumentError` |
| `set_document_embedding(doc_id, embedding)` | Replace an existing vector; unknown ID raises `KeyError` |
| `await add_documents(documents, embeddings=None)` / `upsert_documents(...)` | Embed when vectors are omitted; incorrect model response count raises `ProviderContractError` |
| `await delete_documents(ids)` / `delete_by_filter(filters)` | Return number removed; rebuild BM25 |
| `await list_documents()` | Return a new list of stored `KnowledgeDocument` objects |
| `await bm25_search(query, top_k=30, filters=None)` / `vector_search(...)` | Return `list[RetrievalResult]`; vector search calls the selected model unless the index is empty |
| `await search(request, top_k=5, candidate_k=30)` / `search_with_trace(...)` | Return result list / typed response; a `KnowledgeSearchRequest` takes precedence over separate count arguments |

Invalid vector dimensions/nonfinite values raise `ProviderContractError`. Replacement, upsert and deletion publish complete index states. Each search retains one document/vector/BM25 snapshot across model awaits; concurrent host updates become visible to the next search. Failed updates preserve the previous index. Host shutdown does not close mounted indexes or borrowed models. An empty object/cache remains a valid resource.

## Ingestion and data contracts

`LocalFileIngestionPipeline(chunker=None, parsers=None, workspace="", namespace="", default_metadata=None)` uses `SemanticChunker` and text/PDF parsers when omitted; an explicit empty parser list stays empty. `ingest(sources)` returns `IngestionResult(documents, sources, errors)` without writing an index. The host must inspect errors before publishing. Missing/outside-workspace files, unsupported explicit sources and parser `OSError`/`ValueError`/`RuntimeError` are reported per source. Directory traversal errors are reported per source. Scanning selects supported extensions and checks each resolved file against the workspace, including symlinks. Source metadata errors are reported rather than replaced with invented timestamps. Empty text is omitted. Other errors propagate.

`DocumentParser` implements `supports(path)` and `parse(path) -> SourceDocument | None`. `TextDocumentParser` reads UTF-8 and metadata; `PdfDocumentParser` requires PyMuPDF, reads page text and always closes the PDF. Missing PyMuPDF raises `RuntimeError` caused by `ImportError`. `SemanticChunker(max_chunk_size=2000, chunk_overlap=200)` converts sizes to integers and clamps to at least 128/0; `chunk_document(content, source="", title="")` preserves heading context, source punctuation and word separators, and returns `list[Chunk]`. Overlap retains the original source characters without inserting line breaks. None of these helpers creates an embedding model.

| Public data type | Fields / behavior |
| --- | --- |
| `Chunk` | content, content_with_context, source, heading_path, chunk_index, content_hash, metadata; `to_dict()` |
| `SourceDocument` / `IngestionResult` | id/text/source/metadata; documents/sources/errors |
| `KnowledgeDocument` | id, text, source, metadata |
| `KnowledgeFilter` | namespace, metadata, source, source_prefix, allowed_acl_tags; `matches(document)`; invalid ACL lists raise `TypeError` |
| `KnowledgeSearchRequest` | query, top_k=5, candidate_k=30, filters=None, min_score=None, include_trace=False |
| `RetrievalResult` | id/text/score/retrieval, source/metadata/citation/highlights; `to_dict()` rounds displayed scores to four decimals |
| `RetrievalTrace` | query, rewritten_queries, candidate_count, returned_count, filtered, reranked; `to_dict()` |
| `KnowledgeSearchResponse` | results, trace=None, ranked=False, metadata={}; `to_dict()` |
| `KnowledgeIndex` | `mode` plus async `search_with_trace(request)`; both official indexes implement this contract |

A ranked response retains backend order and threshold semantics; an unranked response is sorted/filtered by score. The tool returns `mode`, `results`, optional `trace`, and response metadata in `sources`. There is no multi-index fusion in the plugin. Backend exceptions propagate.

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

Here host, template and models are already assembled. Enable knowledge and an execution strategy, and authorize `knowledge_read`. See the runnable [example](../../../../../examples/03_rag_agent/run.py). The factory must create a new KnowledgeBase when invoked, not return an instance created on another thread. The adapter owns the returned resource; the host owns and closes the adapter.

| API | Return and failure | Effects and ownership |
| --- | --- | --- |
| `WenSuoKnowledgeIndex(factory, *, max_pending=8)` | Non-callable factory: TypeError; non-positive/non-integer capacity: ValueError; requires a running event loop | Creates a single-worker executor; the first operation invokes the factory there. Capacity includes running and submitted queued queries |
| `await search_with_trace(request, top_k=5, candidate_k=30)` | KnowledgeSearchResponse; request object or string; object fields take precedence; SDK and factory errors propagate | Strict synchronization, retrieval and conversion run on the resource's creating thread; derived index/parse/vector caches may change, gaps are not recorded |
| `await search(request, top_k=5, candidate_k=30)` | list[RetrievalResult], [] on no match | Same query; use search_with_trace to retain response-level state |
| `await aclose()` / async context exit | Reports background query/cleanup failures as an exception group | Rejects new queries, joins submitted work, closes the resource on its thread, then joins the executor. Cancelling a close waiter does not cancel cleanup. A resource close failure retains its thread for an aclose retry |
| Async context entry / subsequent operations | RuntimeError on a different event loop or after close | Host/Agent shutdown does not close the mounted index; close the Host before the index |

Cancelling while waiting for capacity submits no query. Cancelling after submission only ends the wait; background synchronization/retrieval may continue and write the derived index. Await aclose before ending the event loop; detached failures are reported there. Thread computation is not forcibly interrupted. This file-backed resource offers search and reading methods, implements KnowledgeIndex with search/read operations instead of document CRUD. Search and reading share the same capacity, cancellation handling and shutdown queue. Use WenSuo's public SDK for synchronization and rebuild management.

Every query uses strict=True, record_gaps=False and missing_scope="filtered". Parse failures and lock conflicts raise instead of returning partial or stale success. Strict queries hold the writer lock through synchronization and retrieval. This adapter serializes one instance's requests; conflicts with other writers still fail. The knowledge_search read-only declaration means source documents are not modified; derived index/cache writes remain possible.

Filter mapping: namespace → WenSuo scope, source → exact doc_id, source_prefix → path prefix. Sources are relative to the knowledge root. Nonempty arbitrary metadata or allowed_acl_tags raise ValueError: they have no equivalent contract and are never silently ignored or treated as ordinary tags. Bind the factory to an authorized document directory; model-supplied filters are not authorization. Hosts needing richer access control supply their own conforming retrieval resource.

candidate_k controls the requested candidate count; include_trace enables diagnostics. Omitting min_score retains WenSuo’s reranking threshold. Explicit zero is still a probability threshold and requires reranking. Fusion scores are not probabilities. WenSuo configuration owns its models and ranking.

WenSuo returns ranked=True: backend order and thresholds remain intact. Per-hit metadata retains backend_rank and backend_score. The plugin uses only this mounted index.

Response metadata retains backend, stale, sync_status, score_kind, missing_identifiers, query, schema_version and optional diagnostics, including on empty results. The tool's sources array carries this metadata independently of optional trace. Model-visible text includes synchronization state, missing identifiers, score kind and citations. Citations retain document/chunk IDs, heading paths, location and doc_sha256. Truncation is explicit; locations describe the full source span. Use the version-bound reading interface below for subsequent source checks. The model sees document titles and compact synchronization state; full diagnostics stay in the structured sources payload. Numeric hit scores are displayed only with include_trace.

## Real vector retrieval evaluation

The source repository includes `tests/benchmarks/knowledge_retrieval.py` and the fixed `knowledge_queries.json` query set. Install the knowledge extra, pytest and pytest-asyncio, then run from the repository root:

```bash
python -m tests.benchmarks.knowledge_retrieval --out /tmp/knowledge-bge-run --threads 2 --rounds 3
AXC_WENSUO_MODELS_DIR="$HOME/.cache/wensuo/models" python -m pytest tests/acceptance/test_wensuo_dense.py tests/benchmarks/test_knowledge_metrics.py -q
```

The output directory must not exist. Prepare model assets explicitly beforehand (WenSuo provides `ws models download`). The default model directory is `~/.cache/wensuo/models/bge-small-zh-v1.5`; override its parent with `--models-dir`. The harness verifies official model checksums and runs real ONNX CPU inference without downloading assets or substituting hash embeddings.

The harness snapshots current docs and Chinese plugin guides with hashes. Fixed identifier, paraphrase, English and no-answer queries run in separate processes for external BGE, WenSuo-BGE fusion and dense-only diagnosis. All use top_k=5, candidate_k=30, no rewriting/reranking and fixed query-order seeds. Backend chunking differs; this compares integration paths, not algorithms on identical chunks.

results.json retains per-query passages, sources, ranks and timings. Metrics include single-passage evidence Hit@1/5, MRR@5, document Hit@5, evidence coverage within a fixed 2000-character text budget, returned text length and no-answer return rate. Predetermined phrase groups within a passage provide an auditable retrieval proxy, not generated-answer accuracy. Paraphrases of one topic are not independent business samples. The character budget checks chunk-length effects but does not equalize token counts.

Performance includes process-cold indexing plus first query, warm P50/P95, peak process RSS, WenSuo index size, and actual add/update/delete/read/reopen operations. Query timing includes strict synchronization; model downloading is excluded. Peak RSS includes loading and indexing rather than steady-state residency. Results depend on the document snapshot, machine and settings, and are not production SLAs. Evaluate default fusion on your own corpus; the plugin supports the two modes documented above.

The real-model acceptance test exercises public Host/Agent search, version-bound reading, shutdown and reopening, verifying that dense candidates are present. It explicitly skips without the model-directory environment variable; a skip is not acceptance. Its generation provider supplies deterministic tool requests, so it does not evaluate LLM answer quality.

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

Search hits from a readable backend with document ID/hash receive `metadata.readable=true` and a continuation hint; hits without these fields are not advertised as readable. With index constructed as above:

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

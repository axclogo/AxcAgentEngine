"""Translate WenSuo requests without changing retrieval semantics. 转换文索请求而不改变检索语义。"""

from __future__ import annotations

from typing import Any

from .retrieval import (
	KnowledgeSearchRequest,
	KnowledgeSearchResponse,
	RetrievalResult,
	RetrievalTrace,
	normalize_filter,
)


def search_options(request: KnowledgeSearchRequest) -> Any:
	from axc_wensuo import Filters, SearchOptions

	filters = normalize_filter(request.filters)
	if filters.metadata or filters.allowed_acl_tags:
		raise ValueError(
			"WenSuo does not support arbitrary metadata or ACL filters; bind an authorized source directory"
		)
	return SearchOptions(
		filters=Filters(
			scope=(filters.namespace,) if filters.namespace else (),
			doc_ids=(filters.source,) if filters.source else (),
			path_prefix=filters.source_prefix or None,
		),
		strict=True,
		record_gaps=False,
		candidates=request.candidate_k,
		min_score=request.min_score,
		diagnostics=request.include_trace,
		missing_scope="filtered",
	)


def search_response(raw: Any, include_trace: bool) -> KnowledgeSearchResponse:
	metadata = raw.to_dict()
	del metadata["results"]
	metadata["backend"] = "wensuo"
	trace = None
	if include_trace:
		diagnostics = raw.diagnostics
		trace = RetrievalTrace(
			query=raw.query,
			rewritten_queries=[raw.query],
			candidate_count=diagnostics.unique_candidates,
			returned_count=diagnostics.returned,
			filtered=bool(diagnostics.filters),
			reranked=diagnostics.rerank_executed,
		)
	return KnowledgeSearchResponse(
		results=[_hit(hit, raw.score_kind) for hit in raw.results], trace=trace, ranked=True, metadata=metadata
	)


def _hit(hit: Any, score_kind: str) -> RetrievalResult:
	citation = {
		"source": hit.doc_id,
		"document_id": hit.doc_id,
		"chunk_id": hit.chunk_id,
		"title": hit.doc_title,
		"heading_path": list(hit.title_path),
		"location": hit.location.to_dict(),
		"doc_sha256": hit.doc_sha256,
	}
	return RetrievalResult(
		id=hit.chunk_id,
		text=hit.text,
		score=hit.score,
		retrieval="wensuo",
		source=hit.doc_id,
		citation=citation,
		metadata={
			"namespace": hit.scope,
			"backend_rank": hit.rank,
			"backend_score": hit.score,
			"score_kind": score_kind,
			"sources": dict(hit.sources),
			"truncated": hit.truncated,
			"expanded": hit.expanded,
		},
	)

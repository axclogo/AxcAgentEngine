"""One explicitly selected knowledge backend. 仅使用一个显式选择的知识检索后端。"""

from __future__ import annotations

import json
from pathlib import Path

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.kernel import load_manifest

from ._support.retrieval import KnowledgeFilter, KnowledgeSearchRequest, KnowledgeSearchResponse, normalize_filter
from .config_schema import KNOWLEDGE_CONFIG_SCHEMA, RETRIEVAL_MODES
from .declarations import CAPABILITY_DECLARATIONS, TOOL_DECLARATIONS, TOOL_DESCRIPTIONS
from .reading import reading_response, reading_tools


class KnowledgePlugin(BasePlugin):
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	priority = 20
	config_schema = KNOWLEDGE_CONFIG_SCHEMA
	tool_declarations = TOOL_DECLARATIONS
	capability_declarations = CAPABILITY_DECLARATIONS

	def initialize(self, config: dict, plugin_ctx) -> None:
		super().initialize(config, plugin_ctx)
		unknown = set(config) - {"enabled", "mode", "namespace", "filters", "candidate_k", "include_trace"}
		if unknown:
			raise ValueError(f"Unknown knowledge configuration: {sorted(unknown)}")
		self._mode = config.get("mode", "WenSuo-BGE")
		if self._mode not in RETRIEVAL_MODES:
			raise ValueError(f"Unsupported knowledge mode: {self._mode}")
		unused = [
			name for name in plugin_ctx.resources.names() if name.startswith("knowledge.") and name != "knowledge.index"
		]
		if unused:
			raise ValueError(f"Unsupported knowledge resources: {unused}; mount only knowledge.index")
		self._index = plugin_ctx.resources.require("knowledge.index")
		if getattr(self._index, "mode", None) != self._mode:
			raise ValueError(f"knowledge.index must declare mode {self._mode}")
		if not callable(getattr(self._index, "search_with_trace", None)):
			raise TypeError("knowledge.index must implement async search_with_trace(request)")
		self._default_filter = normalize_filter(config.get("filters", {}), namespace=config.get("namespace", ""))
		self._default_candidate_k = config.get("candidate_k", 30)
		if type(self._default_candidate_k) is not int or self._default_candidate_k <= 0:
			raise ValueError("knowledge.candidate_k must be a positive integer")
		self._include_trace_default = config.get("include_trace", False)

	def get_tools(self) -> list[ToolDefinition]:
		return [
			ToolDefinition(
				name="knowledge_search",
				display_name="搜索知识库",
				description=TOOL_DESCRIPTIONS["knowledge_search"],
				parameters={
					"type": "object",
					"properties": {
						"query": {"type": "string", "description": "搜索关键词或问题"},
						"top_k": {"type": "integer", "description": "返回结果数量", "default": 5, "minimum": 1},
						"candidate_k": {
							"type": "integer",
							"description": "候选召回数量",
							"default": self._default_candidate_k,
							"minimum": 1,
						},
						"namespace": {"type": "string", "description": "知识库命名空间"},
						"filters": {"type": "object", "description": '元数据过滤条件，如 {"document_id": "..."}'},
						"allowed_acl_tags": {
							"type": "array",
							"items": {"type": "string"},
							"description": "调用方已授权的 ACL tag",
						},
						"min_score": {"type": "number", "description": "显式最低分；文索仅支持重排概率阈值"},
						"include_trace": {"type": "boolean", "description": "是否返回检索 trace", "default": False},
					},
					"required": ["query"],
				},
				is_read_only=True,
				capability="knowledge_read",
				risk_level="safe",
				execute=self._tool_knowledge_search,
			)
		] + reading_tools(self._index)

	async def _tool_knowledge_search(self, args: dict, context: dict) -> ToolOutput:
		query = args["query"].strip()
		if not query:
			return ToolOutput.error("query 不能为空")
		request = KnowledgeSearchRequest(
			query=query,
			top_k=args.get("top_k", 5),
			candidate_k=args.get("candidate_k", self._default_candidate_k),
			filters=_merge_filters(self._default_filter, _tool_filters(args)),
			min_score=args.get("min_score"),
			include_trace=args.get("include_trace", self._include_trace_default),
		)
		response = await self._index.search_with_trace(request)
		if not isinstance(response, KnowledgeSearchResponse):
			raise TypeError("knowledge.index must return KnowledgeSearchResponse")
		response = reading_response(response, self._index)
		results = response.results
		if not response.ranked:
			results = [hit for hit in results if request.min_score is None or hit.score >= request.min_score]
			results = sorted(results, key=lambda hit: hit.score, reverse=True)
		payload = {
			"mode": self._mode,
			"results": [hit.to_dict() for hit in results[: request.top_k]],
			"trace": response.trace.to_dict() if request.include_trace and response.trace else None,
			"sources": [response.metadata] if response.metadata else [],
		}
		return ToolOutput(
			content=payload,
			content_type="json",
			summary=f"knowledge_search：为 '{query}' 找到 {len(payload['results'])} 条结果",
			llm_view=_knowledge_search_llm_view(query, payload),
		)


def _merge_filters(base: KnowledgeFilter, override: KnowledgeFilter | dict | None) -> KnowledgeFilter:
	extra = normalize_filter(override)
	return KnowledgeFilter(
		namespace=extra.namespace or base.namespace,
		source=extra.source or base.source,
		source_prefix=extra.source_prefix or base.source_prefix,
		allowed_acl_tags=list(extra.allowed_acl_tags or base.allowed_acl_tags),
		metadata={**base.metadata, **extra.metadata},
	)


def _tool_filters(args: dict) -> KnowledgeFilter:
	raw = args.get("filters", {})
	if not isinstance(raw, dict):
		raise TypeError("knowledge filters must be an object")
	filter_data = raw.copy()
	if args.get("namespace"):
		filter_data["namespace"] = args["namespace"]
	if "allowed_acl_tags" in args:
		filter_data["allowed_acl_tags"] = args["allowed_acl_tags"]
	return normalize_filter(filter_data)


def _knowledge_search_llm_view(query: str, payload: dict) -> str:
	results = payload["results"]
	lines = [f"Knowledge search\nQuery: {query}", f"Results: {len(results) if results else 'none'}"]
	if not results:
		lines.append("No matching passages within the requested scope; this does not establish absence outside it.")
	for source in payload.get("sources", []):
		state = {key: source[key] for key in ("backend", "stale", "score_kind", "missing_identifiers") if key in source}
		status = source.get("sync_status")
		if isinstance(status, dict) and "incomplete" in status:
			state["sync_status"] = {"incomplete": status["incomplete"]}
		lines.append(f"Retrieval status: {json.dumps(state, ensure_ascii=False)}")
	for index, item in enumerate(results, start=1):
		score = item.get("score", "")
		source = item["source"]
		text = item["text"].strip()
		title = item.get("citation", {}).get("title") or item["id"]
		header = f"{index}. {title}".rstrip()
		if score != "" and payload.get("trace"):
			header += f" | score={score}"
		if source:
			header += f" | source={source}"
		lines.append(header)
		if text:
			lines.append(f"   {text}")
		if item.get("citation"):
			lines.append(f"   Citation: {json.dumps(item['citation'], ensure_ascii=False)}")
		if item.get("metadata", {}).get("readable"):
			lines.append("   Read more with knowledge_read using this citation's document_id and doc_sha256.")
		if item.get("metadata", {}).get("truncated"):
			lines.append(
				"   Text is truncated; citation locates the full source span. 文本已截断，引用定位完整原文范围。"
			)
	return "\n".join(lines)

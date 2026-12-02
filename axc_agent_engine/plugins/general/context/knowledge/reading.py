"""Expose version-bound document reading for capable indexes. 为支持阅读的索引提供版本绑定的原文工具。"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_output import ToolOutput

from ._support.retrieval import KnowledgeSearchResponse
from .declarations import TOOL_DESCRIPTIONS


def reading_response(response: KnowledgeSearchResponse, index: Any) -> KnowledgeSearchResponse:
	if not callable(getattr(index, "read_document", None)):
		return response
	return replace(
		response,
		results=[
			replace(
				hit,
				metadata={
					**hit.metadata,
					"readable": bool(hit.citation.get("document_id") and hit.citation.get("doc_sha256")),
				},
			)
			for hit in response.results
		],
	)


_READ_PARAMETERS = {
	"type": "object",
	"properties": {
		"document_id": {
			"type": "string",
			"minLength": 1,
			"description": "Document ID from a search citation. 搜索引用中的文档 ID。",
		},
		"expected_sha256": {
			"type": "string",
			"minLength": 1,
			"description": "doc_sha256 from that citation. 同一搜索引用中的版本哈希。",
		},
		"section": {
			"type": "string",
			"minLength": 1,
			"description": "Explicit heading path joined with ' > '. 省略时读全文；命中分块可能跨章节。",
		},
		"offset": {
			"type": "integer",
			"minimum": 0,
			"default": 0,
			"description": "Character offset within the document or selected section. 全文或所选章节内的字符偏移。",
		},
		"max_chars": {"type": "integer", "minimum": 1, "maximum": 20000, "default": 20000},
	},
	"required": ["document_id", "expected_sha256"],
	"additionalProperties": False,
}


def reading_tools(index: Any) -> list[ToolDefinition]:
	reader = getattr(index, "read_document", None)
	if reader is None:
		return []
	if not callable(reader):
		raise TypeError("knowledge.index.read_document must be callable")
	return [
		ToolDefinition(
			name="knowledge_read",
			display_name="阅读知识原文",
			description=TOOL_DESCRIPTIONS["knowledge_read"],
			parameters=_READ_PARAMETERS,
			is_read_only=True,
			capability="knowledge_read",
			risk_level="safe",
			execute=_read_executor(reader),
		)
	]


def _read_executor(reader: Callable[..., Awaitable[dict[str, Any] | None]]) -> Callable:
	async def execute(args: dict, context: dict) -> ToolOutput:
		result = await reader(**args)
		if result is None:
			return ToolOutput.error("Document or section not found; search again. 文档或章节不存在，请重新检索。")
		citation = {key: result[key] for key in ("document_id", "doc_sha256", "section", "offset", "next_offset")}
		lines = [f"Knowledge document: {result['title']}", f"Citation: {json.dumps(citation, ensure_ascii=False)}"]
		if result["next_offset"] is not None:
			lines.append("Continue with knowledge_read using next_offset, the same document, section and hash.")
		else:
			lines.append("End of document or selected section.")
		lines.append(result["text"])
		return ToolOutput(
			content=result, content_type="json", summary=f"knowledge_read: {result['title']}", llm_view="\n".join(lines)
		)

	return execute

"""Expose version-bound document reading for capable indexes. 为支持阅读的索引提供版本绑定的原文工具。"""

import inspect
import json
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput

from ._support.retrieval import KnowledgeSearchResponse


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


def reading_tools(index: Any, declaration: ToolDeclaration) -> list[ToolDefinition]:
	reader = getattr(index, "read_document", None)
	if reader is None:
		return []
	if not callable(reader):
		raise TypeError("knowledge.index.read_document must be callable")
	if not inspect.iscoroutinefunction(reader) and not inspect.iscoroutinefunction(type(reader).__call__):
		raise TypeError("knowledge.index.read_document must be asynchronous")
	return [
		ToolDefinition.from_declaration(declaration, ToolExecution(execute=_read_executor(reader), is_read_only=True))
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

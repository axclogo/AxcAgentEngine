"""Artifact builtin tools. 内置产物工具。"""

from typing import Any

from axc_agent_engine.extensions.artifacts import ArtifactRead, ArtifactSearchMatch
from axc_agent_engine.extensions.tool_output import ToolOutput


class BuiltinArtifactTools:
	async def read(self, args: dict[str, Any], context: dict[str, Any]) -> ToolOutput:
		artifact_id = args.get("artifact_id", "")
		offset = args.get("offset", 0)
		limit = args.get("limit", 4000)
		if not artifact_id:
			return ToolOutput.error("artifact_id cannot be empty")
		artifact_store = context.get("artifact_store")
		if artifact_store is None:
			return ToolOutput.error("ArtifactStore not available")
		read = await artifact_store.read(artifact_id, offset=offset, limit=limit)
		if not read.content:
			return ToolOutput.error(f"Artifact not found: {artifact_id}")
		return ToolOutput.text(
			read.content,
			summary=f"artifact_read：从偏移 {offset} 读取 {len(read.content)} 个字符",
			llm_view=_artifact_read_llm_view(read),
		)

	async def search(self, args: dict[str, Any], context: dict[str, Any]) -> ToolOutput:
		artifact_id = args.get("artifact_id", "")
		query = args.get("query", "")
		if not artifact_id:
			return ToolOutput.error("artifact_id cannot be empty")
		if not query:
			return ToolOutput.error("query cannot be empty")
		artifact_store = context.get("artifact_store")
		if artifact_store is None:
			return ToolOutput.error("ArtifactStore not available")
		results = await artifact_store.search(artifact_id, query)
		rows = [item.to_dict() for item in results]
		if not results:
			return ToolOutput(
				content={"matches": [], "query": query},
				content_type="json",
				summary=f"未找到 '{query}' 的匹配项",
				llm_view=f"No matches for query: {query}",
			)
		return ToolOutput(
			content={"matches": rows, "query": query},
			content_type="json",
			summary=f"找到 {len(results)} 个 '{query}' 的匹配项",
			llm_view=_artifact_search_llm_view(query, results),
		)

	async def page(self, args: dict[str, Any], context: dict[str, Any]) -> ToolOutput:
		artifact_id = args.get("artifact_id", "")
		page = max(1, args.get("page", 1))
		page_size = args.get("page_size", 4000)
		if not artifact_id:
			return ToolOutput.error("artifact_id cannot be empty")
		artifact_store = context.get("artifact_store")
		if artifact_store is None:
			return ToolOutput.error("ArtifactStore not available")
		read = await artifact_store.read_page(artifact_id, page=page, page_size=page_size)
		if not read.content:
			return ToolOutput.error(f"No content at page {page}")
		return ToolOutput.text(
			read.content,
			summary=f"artifact_page：第 {page} 页，{len(read.content)} 个字符",
			llm_view=_artifact_read_llm_view(read),
		)


def _artifact_read_llm_view(read: ArtifactRead) -> str:
	lines = [
		f"Artifact: {read.artifact_id}",
		f"Offset: {read.offset}",
		f"Size: {read.size}",
		f"Next offset: {read.next_offset if read.next_offset is not None else '<eof>'}",
		"内容:",
		read.content,
	]
	return "\n".join(lines)


def _artifact_search_llm_view(query: str, results: list[ArtifactSearchMatch]) -> str:
	lines = [f"Search results for: {query}", f"Matches: {len(results)}"]
	for index, item in enumerate(results, start=1):
		offset = item.offset
		preview = item.text.strip()
		location = f" at offset {offset}"
		lines.append(f"{index}. Match{location}")
		if preview:
			lines.append(f"   {preview}")
	return "\n".join(lines)

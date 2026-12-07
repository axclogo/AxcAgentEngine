"""HTTP builtin tool and shared SSRF policy. 内置 HTTP 工具及共享 SSRF 检查。"""

from typing import Any

from axc_agent_engine.extensions.tool_output import ToolArtifactRef, ToolOutput
from axc_agent_engine.plugin_support.common import bounded_int
from axc_agent_engine.plugin_support.http_policy import HttpUrlPolicy, is_blocked_ip

BuiltinHttpPolicy = HttpUrlPolicy
MAX_TOOL_TIMEOUT = 600
HTTP_RESULT_EXTERNALIZE_BYTES = 10 * 1024 * 1024

__all__ = [
	"HTTP_RESULT_EXTERNALIZE_BYTES",
	"MAX_TOOL_TIMEOUT",
	"BuiltinHttpPolicy",
	"BuiltinHttpTools",
	"is_blocked_ip",
]


class BuiltinHttpTools:
	def __init__(
		self,
		httpx_module: Any,
		http_policy: BuiltinHttpPolicy | None = None,
	) -> None:
		self._httpx = httpx_module
		self._http_policy = BuiltinHttpPolicy() if http_policy is None else http_policy

	async def request(self, args: dict[str, Any], context: dict[str, Any]) -> ToolOutput:
		url = args.get("url", "")
		if not url:
			return ToolOutput.error("url cannot be empty")
		url_error = await self._http_policy.validate_url(url)
		if url_error:
			return ToolOutput.error(url_error)
		timeout = bounded_int(args.get("timeout", 30), 1, MAX_TOOL_TIMEOUT)
		try:
			async with self._httpx.AsyncClient(timeout=timeout) as client:
				resp = await client.request(
					args.get("method", "GET").upper(),
					url,
					headers=args.get("headers", {}),
					json=args.get("body"),
				)
		except self._httpx.HTTPError as error:
			return ToolOutput.error(str(error))
		body = resp.text
		artifacts = []
		artifact_store = context.get("artifact_store")
		artifact_id = ""
		if artifact_store is not None and len(body.encode()) > HTTP_RESULT_EXTERNALIZE_BYTES:
			ref = await artifact_store.write_text(body, {"url": url}, kind="text")
			artifacts.append(ref)
			artifact_id = ref.id
		content_data: dict[str, Any] = {
			"status": resp.status_code,
			"headers": dict(resp.headers),
			"content_type": resp.headers.get("content-type", ""),
			"body": "" if artifact_id else body,
			"externalized": bool(artifact_id),
		}
		if artifact_id:
			content_data["body_artifact_id"] = artifact_id
		summary = f"HTTP {resp.status_code} 来自 {url}（{len(body.encode())} 字节）"
		llm_view = _http_llm_view(url, content_data, artifacts[0] if artifacts else None)
		return ToolOutput(
			content=content_data, content_type="json", summary=summary, llm_view=llm_view, artifacts=artifacts
		)


def _http_llm_view(url: str, content: dict[str, Any], artifact: ToolArtifactRef | None) -> str:
	lines = [
		f"http_request {url}",
		f"status: {content['status']}",
		f"content_type: {content.get('content_type', '')}",
	]
	if artifact:
		lines.extend(
			[
				"完整响应体已外部化。",
				f"artifact_id: {artifact.id}",
				f"size: {artifact.size} bytes",
				"内容已完整外部化；请用 artifact_read/artifact_page 按需读取。",
			]
		)
	else:
		lines.extend(["body:", str(content.get("body", ""))])
	return "\n".join(lines)

"""Read-only webpage fetching tool. 只读网页抓取工具。"""

from pathlib import Path
from typing import Any

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.kernel import load_manifest
from axc_agent_engine.plugins.general.integration.webfetch.client import (
	WebFetchClient,
	WebFetchError,
	WebFetchOptions,
	WebFetchResult,
)
from axc_agent_engine.plugins.general.integration.webfetch.config_schema import WEBFETCH_CONFIG_SCHEMA
from axc_agent_engine.plugins.general.integration.webfetch.declarations import (
	CAPABILITY_DECLARATIONS,
	TOOL_DECLARATIONS,
	TOOL_DESCRIPTIONS,
)

MAX_INLINE_LINES = 2000


class WebFetchPlugin(BasePlugin):
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	config_schema = WEBFETCH_CONFIG_SCHEMA
	tool_declarations = TOOL_DECLARATIONS
	capability_declarations = CAPABILITY_DECLARATIONS

	def initialize(self, config: dict, plugin_ctx: PluginContext) -> None:
		super().initialize(config, plugin_ctx)
		self._timeout = _bounded(config, "timeout", 30, 1, 120)
		self._max_bytes = _bounded(config, "max_bytes", 5 * 1024 * 1024, 1, 50 * 1024 * 1024)
		self._max_redirects = _bounded(config, "max_redirects", 10, 0, 20)
		self._inline_bytes = _bounded(config, "inline_bytes", min(50 * 1024, self._max_bytes), 1, self._max_bytes)
		self._user_agent = config.get("user_agent", WebFetchOptions().user_agent)
		if not isinstance(self._user_agent, str) or not self._user_agent.strip():
			raise ValueError("webfetch.user_agent must be a nonempty string")

	def get_tools(self) -> list[ToolDefinition]:
		return [
			ToolDefinition(
				name="webfetch",
				display_name="抓取网页",
				description=TOOL_DESCRIPTIONS["webfetch"],
				parameters={
					"type": "object",
					"properties": {
						"url": {"type": "string", "description": "要抓取的 HTTP 或 HTTPS URL"},
						"format": {
							"type": "string",
							"enum": ["text", "markdown", "html"],
							"default": "markdown",
						},
						"timeout": {
							"type": "integer",
							"minimum": 1,
							"maximum": 120,
							"description": "可选的总超时秒数",
						},
					},
					"required": ["url"],
				},
				capability="webfetch_read",
				risk_level="safe",
				is_read_only=True,
				timeout=120,
				execute=self._webfetch,
			)
		]

	async def _webfetch(self, args: dict[str, Any], context: dict[str, Any]) -> ToolOutput:
		"""Fetch and present one page through the shared tool pipeline. 通过共享工具管道抓取并呈现一个页面。"""
		options = WebFetchOptions(
			format=args.get("format", "markdown"),
			timeout=args.get("timeout", self._timeout),
			max_bytes=self._max_bytes,
			max_redirects=self._max_redirects,
			user_agent=self._user_agent,
		)
		try:
			result = await WebFetchClient().fetch(args["url"], options)
		except WebFetchError as exc:
			return ToolOutput.error(f"webfetch failed: {exc}")
		return await self._present(result, context)

	async def _present(self, result: WebFetchResult, context: dict[str, Any]) -> ToolOutput:
		"""Externalize large content only when storage and a reader are available. 仅在存储与读取工具均可用时外部化大正文。"""
		size = len(result.output.encode("utf-8"))
		store = context.get("artifact_store")
		artifact_id = ""
		artifacts = []
		output = result.output
		externalized = False
		if size > self._inline_bytes:
			if store is None or not self._can_read_artifacts():
				return ToolOutput.error(
					"webfetch content exceeds the inline limit; configure an artifact store and activate "
					"artifact_read or artifact_page"
				)
			ref = await store.write_text(
				result.output,
				{"url": result.url, "content_type": result.content_type},
				kind="text",
			)
			artifacts.append(ref)
			artifact_id = ref.id
			output = _preview(result.output, self._inline_bytes)
			externalized = True
		content = {
			"url": result.url,
			"content_type": result.content_type,
			"output": output,
			"bytes": size,
			"truncated": result.truncated,
			"externalized": externalized,
			"artifact_id": artifact_id,
		}
		return ToolOutput(
			content=content,
			content_type="json",
			summary=f"webfetch {result.url} ({size} bytes)",
			llm_view=_llm_view(content),
			artifacts=artifacts,
		)

	def _can_read_artifacts(self) -> bool:
		"""Return whether the Agent can read externalized content. 判断 Agent 是否具备外部化正文的读取工具。"""
		registry = self._plugin_ctx.tool_registry
		if registry is None:
			return False
		return any(
			(tool := registry.get(name)) is not None and not tool.deferred
			for name in ("artifact_read", "artifact_page")
		)


def _bounded(config: dict, key: str, default: int, minimum: int, maximum: int) -> int:
	"""Read a strict bounded integer configuration value. 读取严格的有界整数配置值。"""
	value = config.get(key, default)
	if type(value) is not int or not minimum <= value <= maximum:
		raise ValueError(f"webfetch.{key} must be an integer between {minimum} and {maximum}")
	return value


def _preview(text: str, maximum: int) -> str:
	"""Return a UTF-8-safe prefix bounded by bytes and lines. 返回受字节和行数限制的 UTF-8 安全前缀。"""
	prefix = text.encode("utf-8")[:maximum].decode("utf-8", errors="ignore")
	lines = prefix.splitlines(keepends=True)
	return "".join(lines[:MAX_INLINE_LINES])


def _llm_view(content: dict[str, Any]) -> str:
	"""Build the model-visible view with an artifact read hint. 构造带附件读取提示的模型可见视图。"""
	lines = [
		f"webfetch {content['url']}",
		f"content_type: {content['content_type']}",
		f"bytes: {content['bytes']}",
		f"truncated: {content['truncated']}",
	]
	if content["externalized"]:
		lines.extend(
			[
				"完整正文已外部化。",
				f"artifact_id: {content['artifact_id']}",
				"请使用 artifact_read/artifact_page 按需读取完整内容。",
			]
		)
	lines.extend(["content:", content["output"]])
	return "\n".join(lines)

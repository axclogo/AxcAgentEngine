"""Compress plugin context management. 压缩插件的上下文管理。"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.compaction import CompactionState, emit_compaction
from axc_agent_engine.extensions.errors import InvalidArgumentError, LLMError, StateConflictError
from axc_agent_engine.extensions.events import Event, EventType
from axc_agent_engine.extensions.execution_hooks import current_execution_hooks
from axc_agent_engine.extensions.model_calls import AUXILIARY_MODEL
from axc_agent_engine.kernel import load_manifest
from axc_agent_engine.plugin_support.context_budget import estimate_tokens
from axc_agent_engine.plugin_support.receipts import PERSISTENT_TOOL_RESULTS_PREFIX, protected_receipt_message
from axc_agent_engine.plugins.general.context.compress.config_schema import COMPRESS_CONFIG_SCHEMA
from axc_agent_engine.plugins.general.context.compress.context.boundary import (
	CompressionBoundary,
	CompressionBoundaryStore,
	InMemoryCompressionBoundaryStore,
	KVCompressionBoundaryStore,
)
from axc_agent_engine.plugins.general.context.compress.context.file_cache import FileReadCache
from axc_agent_engine.plugins.general.context.compress.context.normalizer import normalize_messages
from axc_agent_engine.plugins.general.context.compress.context.packer import pack_context
from axc_agent_engine.plugins.general.context.compress.context.recall import (
	local_recall,
	read_recall_resource,
	write_recall_resource,
)
from axc_agent_engine.plugins.general.context.compress.context.recent_window import select_recent_window
from axc_agent_engine.plugins.general.context.compress.context.summarizer import SessionSummarizer, summary_message
from axc_agent_engine.plugins.general.context.compress.context.tool_result import (
	externalize_large_tool_output,
)
from axc_agent_engine.plugins.general.context.compress.context.tool_summary import (
	ToolObservation,
	ToolSummaryService,
	observation_from_output,
	tool_summaries_message,
)

if TYPE_CHECKING:
	from axc_agent_engine.extensions.context import PluginContext
	from axc_agent_engine.extensions.execution import ExecutionContext
	from axc_agent_engine.extensions.tool_output import ToolOutput


DEFAULT_DURABLE_TOOLS = {"delegate_task", "delegate_tasks", "wait_task", "inspect_task", "knowledge_search"}
DEFAULT_DURABLE_CAPABILITIES = {"agent_call", "knowledge_search"}


class CompressPlugin(BasePlugin):
	"""Context management plugin exposed under the historical name compress. 以 compress 名称提供的上下文管理插件。"""

	category = "capability"
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	services = (AUXILIARY_MODEL,)
	priority = 80
	config_schema = COMPRESS_CONFIG_SCHEMA
	host_operations = ("get_compaction_state", "compact_session")
	exclusive_host_operations = ("compact_session",)
	tool_declarations = ()
	capability_declarations = ()

	@classmethod
	def optional_resources_for(cls, config: dict) -> tuple[str, ...]:
		names = []
		if _nested(config, "recall", "enabled", True) and (name := _nested(config, "recall", "resource", "")):
			names.append(name)
		if _nested(config, "boundary", "enabled", True) and (name := _nested(config, "boundary", "resource", "")):
			names.append(name)
		return tuple(dict.fromkeys(names))

	def initialize(self, config: dict, plugin_ctx: PluginContext) -> None:
		super().initialize(config, plugin_ctx)
		self._config = config
		if _nested(config, "recall", "enabled", True) and (name := _nested(config, "recall", "resource", "")):
			resource = plugin_ctx.resources.require(name)
			if not callable(getattr(resource, "search", None)) or not callable(getattr(resource, "add_texts", None)):
				raise TypeError("Recall resource must implement search and add_texts")
		self.supports_session_fork = not (
			_nested(config, "recall", "enabled", True) and _nested(config, "recall", "resource", "")
		)
		self._boundary_store: CompressionBoundaryStore | None = None
		if _nested(config, "boundary", "enabled", True):
			resource_name = _nested(config, "boundary", "resource", "")
			if resource_name:
				self._boundary_store = plugin_ctx.resources.require(resource_name, CompressionBoundaryStore)
			elif plugin_ctx.kv_store is not None:
				self._boundary_store = KVCompressionBoundaryStore(plugin_ctx.kv_store)
			else:
				self._boundary_store = InMemoryCompressionBoundaryStore()

	async def call_host_operation(self, name: str, ctx: ExecutionContext) -> CompactionState | None:
		if name not in self.host_operations:
			raise InvalidArgumentError(f"Unknown compress operation: {name}")
		if self._boundary_store is None:
			raise StateConflictError("压缩边界持久化已关闭")
		run = self._run(ctx)
		await run.load_boundary(ctx)
		if name == "compact_session":
			await run.compact(ctx, "manual")
		boundary = await self._boundary_store.load(ctx.state.metadata["agent_name"], ctx.state.metadata["session_id"])
		if boundary is None or not boundary.summary:
			return None
		return CompactionState(boundary.summary, boundary.rounds_covered, boundary.round_count, boundary.updated_at)

	def capture_session(self, ctx: ExecutionContext) -> dict:
		return self._run(ctx).capture_session(ctx)

	async def restore_session(self, ctx: ExecutionContext, state: dict) -> None:
		await self._run(ctx).restore_session(ctx, state)

	async def on_session_reset(self, agent_name: str, session_id: str) -> None:
		store = self._boundary_store
		if store is None:
			return
		if session_id:
			await store.delete(agent_name, session_id)
		else:
			await store.clear(agent_name)

	def _run(self, ctx: ExecutionContext) -> CompressionRun:
		def create_run() -> CompressionRun:
			metadata = ctx.state.metadata
			scope = {"agent": metadata.get("agent_name", ""), "session": metadata.get("session_id", "")}
			if not scope["session"]:
				scope["run"] = metadata.get("run_id") or uuid4().hex
			return CompressionRun(self._config, self._plugin_ctx, self._boundary_store, scope)

		return ctx.get_plugin_state(self.name, create_run)

	async def on_execution_start(self, exec_ctx: ExecutionContext) -> None:
		await self._run(exec_ctx).load_boundary(exec_ctx)

	async def transform_messages(
		self, messages: list[dict], exec_ctx: ExecutionContext, current_message: str = ""
	) -> list[dict]:
		run = self._run(exec_ctx)
		exec_ctx.runtime.context_token_budget = max(0, run._max_input - run._reserve_output)
		run.tool_schema_tokens = exec_ctx.runtime.tool_schema_tokens
		return await run.transform(
			messages,
			current_message,
			protected_receipt_message(exec_ctx),
			current_execution_hooks().required_prompt(exec_ctx),
		)

	async def post_tool_call(
		self, exec_ctx: ExecutionContext, tool_name: str, arguments: dict, result: ToolOutput, duration_ms: int
	) -> ToolOutput:
		return await self._run(exec_ctx).post_tool_call(exec_ctx, tool_name, arguments, result, duration_ms)

	async def on_round_end(
		self, exec_ctx: ExecutionContext, user_message: str, assistant_message: str, tool_calls: list[dict]
	) -> None:
		await self._run(exec_ctx).on_round_end(exec_ctx, user_message, assistant_message, tool_calls)


class CompressionRun:
	def __init__(
		self, config: dict, plugin_ctx: PluginContext, store: CompressionBoundaryStore | None, scope: dict
	) -> None:
		self.tool_schema_tokens = 0
		self._scope = scope
		self._boundary_store = store
		self._plugin_ctx = plugin_ctx
		self._artifact_threshold = _nested(config, "tool_result", "artifact_threshold_tokens", 4000)
		self._recent_rounds = _nested(config, "recent_window", "rounds", 4)
		self._max_input = _nested(config, "context_window", "max_input_tokens", 24000)
		self._reserve_output = _nested(config, "context_window", "reserve_output_tokens", 4000)
		self._summary_after = _nested(config, "summary", "after_rounds", 8)
		self._summary_enabled = _nested(config, "summary", "enabled", True)
		self._file_cache = FileReadCache(
			max_files=_nested(config, "file_restore", "max_files", 5),
		)
		self._file_restore_enabled = _nested(config, "file_restore", "enabled", True)
		self._tool_summary_enabled = _nested(config, "tool_summary", "enabled", False)
		self._tool_summary_keep = int(_nested(config, "tool_summary", "keep", 8))
		self._tool_summary_service = ToolSummaryService(
			max_chars=_nested(config, "tool_summary", "max_chars", 1200),
			max_observations=_nested(config, "tool_summary", "max_observations", 20),
		)
		self._pending_tool_observations: list[ToolObservation] = []
		self._tool_summaries: list[str] = []
		durable_config = config.get("durable_tools", {})
		self._durable_tool_names = set(DEFAULT_DURABLE_TOOLS)
		self._durable_tool_names.update(durable_config.get("names", []))
		self._durable_capabilities = set(DEFAULT_DURABLE_CAPABILITIES)
		self._durable_capabilities.update(durable_config.get("capabilities", []))
		self._durable_results: list[str] = []
		self._durable_keep = int(durable_config.get("keep", 12))
		self._recall_config = config.get("recall", {})
		self._round_count = 0
		self._rounds_covered = 0
		self._conversation_buffer: list[str] = []
		self._summary = ""
		self._summarizer = SessionSummarizer(
			max_tokens=_nested(config, "summary", "max_tokens", 800),
		)

	def capture_session(self, ctx: ExecutionContext) -> dict:
		return {
			"boundary": self._boundary(ctx).to_dict(),
			"pending": [asdict(item) for item in self._pending_tool_observations],
		}

	async def restore_session(self, ctx: ExecutionContext, state: dict) -> None:
		self._apply_boundary(CompressionBoundary.from_dict(state["boundary"]))
		self._pending_tool_observations = [ToolObservation(**item) for item in state["pending"]]
		await self._save_boundary(ctx)

	async def transform(
		self, messages: list[dict], current_message: str = "", required: dict | None = None, task_prompt: str = ""
	) -> list[dict]:
		normalized = normalize_messages(messages)
		for message in normalized:
			if task_prompt and message.get("content") == task_prompt:
				message["metadata"] = {**message.get("metadata", {}), "durable": True}
		recent = select_recent_window(normalized, self._recent_rounds)
		assembled = await self._assemble_messages(normalized, recent, current_message)
		if required:
			assembled = [m for m in assembled if (m.get("role"), m.get("content")) != ("system", required["content"])]
			assembled.insert(0, required)
		return pack_context(assembled, max(0, self._max_input - self.tool_schema_tokens), self._reserve_output).messages

	async def post_tool_call(
		self, exec_ctx: ExecutionContext, tool_name: str, arguments: dict, result: ToolOutput, duration_ms: int
	) -> ToolOutput:
		self._file_cache.update_from_tool(tool_name, arguments, result)
		if self._tool_summary_enabled:
			self._pending_tool_observations.append(observation_from_output(tool_name, arguments, result, duration_ms))
		self._record_durable_result(tool_name, result)
		return await externalize_large_tool_output(
			result,
			exec_ctx.services.artifact_store,
			self._artifact_threshold,
		)

	async def on_round_end(
		self, exec_ctx: ExecutionContext, user_message: str, assistant_message: str, tool_calls: list[dict]
	) -> None:
		self._round_count += 1
		self._buffer_round(user_message, assistant_message, tool_calls)
		await self._write_recall(user_message, assistant_message)
		await self._summarize_tools(exec_ctx)
		if not await self._maybe_summarize(exec_ctx):
			await self._save_boundary(exec_ctx)

	async def _assemble_messages(
		self,
		all_messages: list[dict[str, Any]],
		recent: list[dict[str, Any]],
		current_message: str,
	) -> list[dict[str, Any]]:
		system = [m for m in recent if m.get("role") in {"system", "developer"}]
		body = [m for m in recent if m.get("role") not in {"system", "developer"}]
		extra: list[dict[str, Any]] = []
		summary = summary_message(self._summary)
		if summary:
			extra.append(summary)
		tool_summary = tool_summaries_message(self._tool_summaries)
		if tool_summary:
			extra.append(tool_summary)
		durable_summary = _durable_results_message(self._durable_results)
		if durable_summary:
			extra.append(durable_summary)
		if self._summary and self._file_restore_enabled:
			file_cache = self._file_cache.message()
			if file_cache:
				extra.append(file_cache)
		recall = await self._recall_message(all_messages, current_message)
		if recall:
			extra.append(recall)
		for message in extra:
			message["metadata"] = {"optional_context": True}
		return system + extra + body

	async def _recall_message(self, messages: list[dict[str, Any]], current_message: str) -> dict[str, str] | None:
		if not self._recall_config.get("enabled", True) or not current_message:
			return None
		items = (
			(await self._read_resource_recall(current_message))
			if self._recall_config.get("resource")
			else local_recall(messages, current_message, self._recall_top_k, self._recall_token_limit)
		)
		lines = [
			_format_recall_item(item, self._recall_full_threshold, self._recall_compressed_threshold) for item in items
		]
		lines = [line for line in lines if line]
		return {"role": "system", "content": "[召回上下文]\n" + "\n".join(lines)} if lines else None

	async def _read_resource_recall(self, current_message: str):
		resource_name = self._recall_config.get("resource", "")
		resource = self._plugin_ctx.resources.require(resource_name)
		return [
			item
			for item in (await read_recall_resource(resource, current_message, self._recall_top_k))
			if item.metadata.get("scope") == self._scope
		]

	async def _write_recall(self, user_message: str, assistant_message: str) -> None:
		if not self._recall_config.get("enabled", True) or not self._recall_config.get("resource"):
			return
		resource_name = self._recall_config.get("resource", "")
		resource = self._plugin_ctx.resources.require(resource_name)
		texts = [text for text in (user_message, assistant_message) if text]
		metadata = [{"round": self._round_count, "scope": self._scope} for _ in texts]
		await write_recall_resource(resource, texts, metadata)

	async def _maybe_summarize(self, ctx: ExecutionContext) -> bool:
		if self._summary_enabled and self._round_count - self._rounds_covered >= self._summary_after:
			await self.compact(ctx, "auto")
			return True
		return False

	async def compact(self, ctx: ExecutionContext, trigger: str) -> None:
		if not self._summary_enabled:
			raise StateConflictError("上下文摘要已关闭")
		if self._round_count <= self._rounds_covered or not self._conversation_buffer:
			raise StateConflictError("没有可压缩的轮次")
		conversation = ([f"Existing summary: {self._summary}"] if self._summary else []) + self._conversation_buffer
		identity = {"agent_name": self._scope["agent"], "session_id": self._scope["session"], "trigger": trigger}
		try:
			summary = await self._summarizer.generate(self._plugin_ctx.utility_model, conversation)
			boundary = self._boundary(ctx)
			boundary.summary, boundary.rounds_covered, boundary.buffer = summary, self._round_count, []
			if self._boundary_store is not None and boundary.session_id and ctx.runtime.cancel_source is None:
				await self._boundary_store.save(boundary)
		except (LLMError, OSError, RuntimeError, ValueError, TypeError) as exc:
			emit_compaction(
				ctx, Event(type=EventType.CONTEXT_COMPACTION_FAILED, metadata={**identity, "error": str(exc)})
			)
			raise
		self._summary, self._rounds_covered = summary, self._round_count
		self._conversation_buffer.clear()
		emit_compaction(
			ctx,
			Event(
				type=EventType.CONTEXT_COMPACTED,
				metadata={
					**identity,
					"rounds_covered": self._rounds_covered,
					"tokens_before": estimate_tokens("\n".join(conversation)),
					"tokens_after": estimate_tokens(summary),
					"summary": summary,
					"created_at": boundary.updated_at,
				},
			),
		)

	async def _summarize_tools(self, ctx: ExecutionContext) -> None:
		if not self._tool_summary_enabled or not self._pending_tool_observations:
			self._pending_tool_observations.clear()
			return
		try:
			summary = await self._tool_summary_service.summarize(
				self._plugin_ctx.utility_model, self._pending_tool_observations
			)
		except (LLMError, OSError, RuntimeError, ValueError, TypeError) as exc:
			emit_compaction(
				ctx,
				Event(
					type=EventType.CONTEXT_COMPACTION_FAILED,
					metadata={
						"agent_name": self._scope["agent"],
						"session_id": self._scope["session"],
						"trigger": "auto",
						"error": str(exc),
						"phase": "tool_summary",
					},
				),
			)
			raise
		self._pending_tool_observations.clear()
		if not summary:
			return
		self._tool_summaries.append(summary)
		if self._tool_summary_keep > 0 and len(self._tool_summaries) > self._tool_summary_keep:
			self._tool_summaries = self._tool_summaries[-self._tool_summary_keep :]
		self._conversation_buffer.append(f"Tool summary: {summary}")

	async def load_boundary(self, exec_ctx: ExecutionContext) -> None:
		if self._boundary_store is None or exec_ctx.runtime.cancel_source is not None:
			return
		agent_name = exec_ctx.state.metadata.get("agent_name", "")
		session_id = exec_ctx.state.metadata.get("session_id", "")
		if not session_id:
			return
		boundary = await self._boundary_store.load(agent_name, session_id)
		if boundary:
			self._apply_boundary(boundary)

	def _apply_boundary(self, boundary: CompressionBoundary) -> None:
		self._summary = boundary.summary
		self._rounds_covered = boundary.rounds_covered
		self._round_count = max(self._round_count, boundary.round_count)
		self._conversation_buffer = list(boundary.buffer)
		self._file_cache.load(boundary.file_cache)
		self._tool_summaries = list(boundary.tool_summaries)
		self._durable_results = list(boundary.durable_results)

	async def _save_boundary(self, exec_ctx: ExecutionContext) -> None:
		if self._boundary_store is None or exec_ctx.runtime.cancel_source is not None:
			return
		if not exec_ctx.state.metadata.get("session_id"):
			return
		await self._boundary_store.save(self._boundary(exec_ctx))

	def _boundary(self, exec_ctx: ExecutionContext) -> CompressionBoundary:
		return CompressionBoundary(
			agent_name=exec_ctx.state.metadata.get("agent_name", ""),
			session_id=exec_ctx.state.metadata.get("session_id", ""),
			summary=self._summary,
			round_count=self._round_count,
			rounds_covered=self._rounds_covered,
			last_message_index=int(exec_ctx.state.current_round),
			buffer=list(self._conversation_buffer),
			file_cache=self._file_cache.dump(),
			tool_summaries=list(self._tool_summaries),
			durable_results=list(self._durable_results),
		)

	def _buffer_round(self, user_message: str, assistant_message: str, tool_calls: list[dict]) -> None:
		if user_message:
			self._conversation_buffer.append(f"User: {user_message}")
		if assistant_message:
			self._conversation_buffer.append(f"Assistant: {assistant_message}")
		for call in tool_calls:
			self._conversation_buffer.append(f"Tool call: {call.get('name', '')}")

	def _record_durable_result(self, tool_name: str, result: ToolOutput) -> None:
		if result.context_records or result.is_error or not self._is_durable_tool(tool_name, result):
			return
		content = result.durable_summary() or result.context_view()
		if not content:
			return
		entry = f"{tool_name}: {content}"
		self._durable_results.append(entry)
		self._conversation_buffer.append(f"Tool result: {entry}")
		if self._durable_keep > 0 and len(self._durable_results) > self._durable_keep:
			self._durable_results = self._durable_results[-self._durable_keep :]

	def _is_durable_tool(self, tool_name: str, result: ToolOutput) -> bool:
		if result.is_durable() or tool_name in self._durable_tool_names:
			return True
		capability = str(result.metadata.get("capability", ""))
		return bool(capability and capability in self._durable_capabilities)

	@property
	def _recall_top_k(self) -> int:
		return int(self._recall_config.get("top_k", 12))

	@property
	def _recall_token_limit(self) -> int:
		return int(self._recall_config.get("token_limit", 4000))

	@property
	def _recall_full_threshold(self) -> float:
		return float(self._recall_config.get("full_threshold", 0.72))

	@property
	def _recall_compressed_threshold(self) -> float:
		return float(self._recall_config.get("compressed_threshold", 0.35))


def _nested(config: dict, section: str, key: str, default: Any) -> Any:
	return config.get(section, {}).get(key, default)


def _format_recall_item(item, full_threshold: float, compressed_threshold: float) -> str:
	if item.score >= full_threshold:
		return f"- {item.text}"
	if item.score >= compressed_threshold:
		return f"- {item.text} [低相关度召回]"
	return ""


def _durable_results_message(results: list[str]) -> dict[str, str] | None:
	lines = [item.strip() for item in results if item and item.strip()]
	if not lines:
		return None
	return {"role": "system", "content": PERSISTENT_TOOL_RESULTS_PREFIX + "\n\n".join(f"- {item}" for item in lines)}

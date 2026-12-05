"""Memory 插件 — 记忆提取/存储/召回/衰减（KVStore 持久化）"""

import asyncio
import logging
import math
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.errors import ConfigError, LLMError, NotFoundError
from axc_agent_engine.extensions.model_calls import AUXILIARY_MODEL, auxiliary_text
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.kernel import load_manifest
from axc_agent_engine.plugin_support.common import bounded_int
from axc_agent_engine.plugins.general.context.memory._support.service import (
	MemoryAttributes,
	MemoryLayer,
	MemoryPolicy,
	MemoryService,
	char_similarity,
	parse_facts_response,
)
from axc_agent_engine.plugins.general.context.memory.config_schema import MEMORY_CONFIG_SCHEMA
from axc_agent_engine.plugins.general.context.memory.declarations import (
	CAPABILITY_DECLARATIONS,
	TOOL_DECLARATIONS,
	TOOL_DESCRIPTIONS,
)

if TYPE_CHECKING:
	from axc_agent_engine.extensions.context import PluginContext
	from axc_agent_engine.extensions.execution import ExecutionContext

from axc_agent_engine.plugins.general.context.memory._prompts import _EXTRACT_PROMPT

logger = logging.getLogger(__name__)

_MEMORY_KEY_PREFIX = "memory:"
_DEFAULT_SENSITIVE_PATTERNS = [
	r"[\w.\-+]+@[\w.\-]+\.[A-Za-z]{2,}",
	r"\b(?:\+?\d[\d\s\-()]{7,}\d)\b",
	r"\b\d{13,19}\b",
]


def _scope_component(value: str) -> str:
	return value.replace("%", "%25").replace("|", "%7C").replace("=", "%3D").replace(":", "%3A")


class MemoryScopeResolver:
	def __init__(self, namespace: str, scope_keys: list[str], include_session_scope: bool) -> None:
		self.namespace = namespace
		self.scope_keys = scope_keys
		self.include_session_scope = include_session_scope

	@property
	def is_private(self) -> bool:
		return self.include_session_scope or "session_id" in self.scope_keys or "run_id" in self.scope_keys

	def scope_id(self, exec_ctx: "ExecutionContext | None") -> str:
		return self.from_metadata(exec_ctx.state.metadata if exec_ctx else {})

	def from_metadata(self, metadata: dict) -> str:
		parts = [_scope_component(self.namespace)]
		for key in self.scope_keys:
			value = metadata.get(key)
			if value not in (None, ""):
				parts.append(f"{_scope_component(key)}={_scope_component(str(value))}")
		if self.include_session_scope and metadata.get("session_id"):
			parts.append(f"session_id={_scope_component(str(metadata['session_id']))}")
		return "|".join(parts)

	def key_prefix(self, scope: str) -> str:
		prefix = "memory-v2:" if "%" in scope else _MEMORY_KEY_PREFIX
		return f"{prefix}{scope}:"


class MemoryPrivacyPolicy:
	def __init__(self, policy: str, patterns: list[Any]) -> None:
		self.policy = policy
		self.patterns = patterns

	def sanitize(self, content: str) -> tuple[str, dict[str, Any]]:
		text = str(content).strip()
		matches = 0
		for pattern in self.patterns:
			found = pattern.findall(text)
			if found:
				matches += len(found)
				if self.policy == "reject":
					return text, {"redacted": False, "rejected": True, "matches": matches}
				if self.policy == "redact":
					text = pattern.sub("[REDACTED]", text)
		return text, {"redacted": matches > 0 and self.policy == "redact", "rejected": False, "matches": matches}


class MemoryRepository:
	def __init__(self, store: Any, scope_resolver: MemoryScopeResolver) -> None:
		self.store = store
		self.scope_resolver = scope_resolver

	async def load_scope(self, scope: str) -> list[dict]:
		if self.store is None:
			return []
		records: list[dict] = []
		prefix = self.scope_resolver.key_prefix(scope)
		for key in await self.store.list_keys(prefix):
			if ":" in key[len(prefix) :]:
				continue
			data = await self.store.find_value(key)
			if data and key == f"{prefix}{data.get('id')}" and data.get("metadata", {}).get("scope", scope) == scope:
				records.append(data)
		return records

	async def save_memory(self, scope: str, memory: dict) -> None:
		if self.store is None:
			return
		await self.store.set_value(f"{self.scope_resolver.key_prefix(scope)}{memory['id']}", memory)

	async def get_memory(self, scope: str, memory_id: str) -> dict | None:
		if self.store is None:
			return None
		return await self.store.find_value(f"{self.scope_resolver.key_prefix(scope)}{memory_id}")

	async def delete_memories(self, scope: str, ids: list[str]) -> None:
		if self.store is None:
			return
		prefix = self.scope_resolver.key_prefix(scope)
		for mem_id in ids:
			try:
				await self.store.delete_value(f"{prefix}{mem_id}")
			except NotFoundError:
				pass  # Eviction may precede the first save. 淘汰可能发生在首次持久化之前。

	async def persist_memories(self, scope: str, memories: list[dict], ids: list[str]) -> None:
		if self.store is None or not ids:
			return
		by_id = {item["id"]: item for item in memories}
		for mem_id in ids:
			item = by_id.get(mem_id)
			if item:
				await self.save_memory(scope, item)


class MemoryWriter(Protocol):
	"""Persist extracted facts with explicit scope. 按明确作用域持久化提取事实。"""

	async def __call__(
		self,
		content: str,
		importance: float,
		*,
		exec_ctx: "ExecutionContext | None" = None,
		attributes: "MemoryWriteAttributes | None" = None,
	) -> None: ...


@dataclass(frozen=True)
class MemoryExtractionCallbacks:
	"""Scope-owned extraction validation and persistence. 作用域持有的提取校验与持久化。"""

	add_memory: MemoryWriter
	is_duplicate: Callable[[str], bool]
	on_failure: Callable[[Exception], Awaitable[None]]


class MemoryExtractionService:
	def __init__(self, min_content_length: int) -> None:
		self.min_content_length = min_content_length

	async def extract_with_llm(
		self, conversation: str, llm: Any, exec_ctx: "ExecutionContext | None", *, callbacks: MemoryExtractionCallbacks
	) -> None:
		prompt = _EXTRACT_PROMPT.format(conversation=conversation)
		try:
			content = await auxiliary_text(llm, prompt, purpose="memory.plugin")
			for item in parse_facts_response(content):
				if len(item["content"]) >= self.min_content_length and not callbacks.is_duplicate(item["content"]):
					layer = MemoryLayer.EPISODIC if item["type"] == "episodic" else MemoryLayer.SEMANTIC
					await callbacks.add_memory(
						content=item["content"],
						importance=item["importance"],
						exec_ctx=exec_ctx,
						attributes=MemoryWriteAttributes(fact_type=item["type"], layer=layer, source="auto_extract"),
					)

		except (LLMError, OSError, RuntimeError, ValueError) as e:
			await callbacks.on_failure(e)
			raise


class MemoryPlugin(BasePlugin):
	"""Persist scoped memory through the host KVStore. 通过宿主 KVStore 持久化作用域记忆。"""

	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	services = (AUXILIARY_MODEL,)
	priority = 20
	requires_persisted_scope = True
	config_schema = MEMORY_CONFIG_SCHEMA
	tool_declarations = TOOL_DECLARATIONS
	capability_declarations = CAPABILITY_DECLARATIONS

	def initialize(self, config: dict, plugin_ctx: "PluginContext") -> None:
		self._context_budget = config.get("context_budget", 2000)
		self._decay_half_life = config.get("decay_half_life", 7)
		self._dedup_threshold = config.get("dedup_threshold", 0.85)
		self._min_content_length = config.get("min_content_length", 50)
		self._scope_resolver = MemoryScopeResolver(
			config.get("namespace", "default"),
			config.get("scope_keys", ["tenant_id", "user_id", "agent_name"]),
			config.get("session_scope", False),
		)
		self._privacy_policy = MemoryPrivacyPolicy(
			config.get("sensitive_policy", "redact"),
			[re.compile(pattern) for pattern in config.get("sensitive_patterns", _DEFAULT_SENSITIVE_PATTERNS)],
		)
		self._max_memories = config.get("max_memories", 10000)
		self._ttl_days = config.get("ttl_days", 0)
		self._auto_extract = config.get("auto_extract", True)
		if self._decay_half_life <= 0:
			raise ConfigError("memory.decay_half_life must be positive")
		if min(self._context_budget, self._min_content_length, self._max_memories, self._ttl_days) < 0:
			raise ConfigError("Memory budgets, content length, capacity and TTL must be non-negative")
		if not math.isfinite(self._dedup_threshold) or not 0 <= self._dedup_threshold <= 1:
			raise ConfigError("memory.dedup_threshold must be between 0 and 1")
		self._plugin_ctx = plugin_ctx
		self._repository = MemoryRepository(plugin_ctx.kv_store, self._scope_resolver)
		self._extraction_service = MemoryExtractionService(self._min_content_length)
		self._scopes: dict[str, ScopeMemory] = {}

	def fork_scope(self, scope: str | None, source: dict, target: dict, state: dict | None) -> str:
		if state is not None and ("memories" in state) != self._scope_resolver.is_private:
			raise ValueError("Fork requires the recorded memory scope configuration")
		for key in self._scope_resolver.scope_keys:
			value = source.get(key)
			if key not in {"agent_name", "session_id", "run_id"} and (value is None or not str(value).strip()):
				raise ValueError(f"Fork requires original memory scope key: {key}")
		if scope != self._scope_resolver.from_metadata(source):
			raise ValueError("Fork identity conflicts with checkpoint memory scope")
		return self._scope_resolver.from_metadata(target)

	def capture_session(self, ctx: "ExecutionContext") -> dict:
		if self._scope_resolver.is_private:
			return {"memories": self._scope(ctx).snapshot_records()}
		return {}

	async def restore_session(self, ctx: "ExecutionContext", state: dict) -> None:
		if "memories" not in state:
			return
		await self._scope(ctx).restore_records(state["memories"])

	def _scope(self, ctx: "ExecutionContext | None") -> "ScopeMemory":
		key = self._scope_resolver.scope_id(ctx)
		if ctx is not None:
			key = ctx.runtime.plugin_scopes.setdefault(self.name, key)
		if key not in self._scopes:
			self._scopes[key] = ScopeMemory(self, key)
		return self._scopes[key]

	async def on_execution_start(self, exec_ctx: "ExecutionContext") -> None:
		await self._scope(exec_ctx).on_execution_start(exec_ctx)

	def inject_context(self, exec_ctx: "ExecutionContext", topic: str = "") -> str:
		return self._scope(exec_ctx).inject_context(exec_ctx, topic)

	async def on_round_end(
		self, exec_ctx: "ExecutionContext", user_message: str, assistant_message: str, tool_calls: list[dict]
	) -> None:
		await self._scope(exec_ctx).on_round_end(exec_ctx, user_message, assistant_message, tool_calls)

	async def on_execution_end(self, exec_ctx: "ExecutionContext", result: str, error: str) -> None:
		await self._scope(exec_ctx).on_execution_end(exec_ctx)

	def get_tools(self) -> list[ToolDefinition]:
		return [
			self._memory_add_definition(),
			self._memory_add_fact_definition(),
			self._memory_add_lesson_definition(),
			self._memory_search_definition(),
			self._memory_list_definition(),
			self._memory_delete_definition(),
			self._memory_export_definition(),
		]

	def _memory_add_definition(self) -> ToolDefinition:
		return ToolDefinition(
			name="memory_add",
			display_name="添加记忆",
			description=TOOL_DESCRIPTIONS["memory_add"],
			parameters={
				"type": "object",
				"properties": {
					"content": {"type": "string", "description": "要记忆的内容"},
					"importance": {
						"type": "number",
						"description": "重要程度 0.0-1.0",
						"minimum": 0,
						"maximum": 1,
						"default": 0.7,
					},
					"layer": {
						"type": "string",
						"description": "记忆层级",
						"enum": [item.value for item in MemoryLayer],
						"default": MemoryLayer.SEMANTIC.value,
					},
					"fact_type": {"type": "string", "description": "事实类型", "default": "fact"},
				},
				"required": ["content"],
			},
			is_read_only=False,
			capability="memory_write",
			risk_level="moderate",
			execute=self._tool_memory_add,
		)

	def _memory_add_fact_definition(self) -> ToolDefinition:
		return ToolDefinition(
			name="memory_add_fact",
			display_name="添加事实记忆",
			description=TOOL_DESCRIPTIONS["memory_add_fact"],
			parameters={
				"type": "object",
				"properties": {
					"content": {"type": "string", "description": "事实内容"},
					"importance": {
						"type": "number",
						"description": "重要程度 0.0-1.0",
						"minimum": 0,
						"maximum": 1,
						"default": 0.7,
					},
					"fact_type": {"type": "string", "description": "事实类型", "default": "fact"},
				},
				"required": ["content"],
			},
			is_read_only=False,
			capability="memory_write",
			risk_level="moderate",
			execute=self._tool_memory_add_fact,
		)

	def _memory_add_lesson_definition(self) -> ToolDefinition:
		return ToolDefinition(
			name="memory_add_lesson",
			display_name="添加经验记忆",
			description=TOOL_DESCRIPTIONS["memory_add_lesson"],
			parameters={
				"type": "object",
				"properties": {
					"content": {"type": "string", "description": "经验教训内容"},
					"importance": {
						"type": "number",
						"description": "重要程度 0.0-1.0",
						"minimum": 0,
						"maximum": 1,
						"default": 0.9,
					},
				},
				"required": ["content"],
			},
			is_read_only=False,
			capability="memory_write",
			risk_level="moderate",
			execute=self._tool_memory_add_lesson,
		)

	def _memory_search_definition(self) -> ToolDefinition:
		return ToolDefinition(
			name="memory_search",
			display_name="搜索记忆",
			description=TOOL_DESCRIPTIONS["memory_search"],
			parameters={
				"type": "object",
				"properties": {
					"query": {"type": "string", "description": "搜索主题"},
					"layer": {"type": "string", "enum": [item.value for item in MemoryLayer]},
					"top_k": {"type": "integer", "default": 5},
				},
			},
			is_read_only=True,
			capability="memory_read",
			risk_level="safe",
			execute=self._tool_memory_search,
		)

	def _memory_list_definition(self) -> ToolDefinition:
		return ToolDefinition(
			name="memory_list",
			display_name="列出记忆",
			description=TOOL_DESCRIPTIONS["memory_list"],
			parameters={
				"type": "object",
				"properties": {
					"layer": {"type": "string", "enum": [item.value for item in MemoryLayer]},
					"limit": {"type": "integer", "default": 20},
				},
			},
			is_read_only=True,
			capability="memory_read",
			risk_level="safe",
			execute=self._tool_memory_list,
		)

	def _memory_delete_definition(self) -> ToolDefinition:
		return ToolDefinition(
			name="memory_delete",
			display_name="删除记忆",
			description=TOOL_DESCRIPTIONS["memory_delete"],
			parameters={
				"type": "object",
				"properties": {
					"id": {"type": "string", "description": "记忆 ID"},
				},
				"required": ["id"],
			},
			is_read_only=False,
			capability="memory_delete",
			risk_level="dangerous",
			execute=self._tool_memory_delete,
		)

	def _memory_export_definition(self) -> ToolDefinition:
		return ToolDefinition(
			name="memory_export",
			display_name="导出记忆",
			description=TOOL_DESCRIPTIONS["memory_export"],
			parameters={
				"type": "object",
				"properties": {
					"layer": {"type": "string", "enum": [item.value for item in MemoryLayer]},
				},
			},
			is_read_only=True,
			capability="memory_read",
			risk_level="safe",
			execute=self._tool_memory_export,
		)

	async def _tool_memory_add(self, args: dict, context: dict):
		"""memory_add 工具实现"""
		return await self._scope(context.get("exec_ctx")).add(args, context)

	async def _tool_memory_add_fact(self, args: dict, context: dict):
		return await self._scope(context.get("exec_ctx")).add_fact(args, context)

	async def _tool_memory_add_lesson(self, args: dict, context: dict):
		return await self._scope(context.get("exec_ctx")).add_lesson(args, context)

	async def _tool_memory_search(self, args: dict, context: dict):
		return await self._scope(context.get("exec_ctx")).search(args, context)

	async def _tool_memory_list(self, args: dict, context: dict):
		return await self._scope(context.get("exec_ctx")).list_memories(args, context)

	async def _tool_memory_delete(self, args: dict, context: dict):
		return await self._scope(context.get("exec_ctx")).delete(args, context)

	async def _tool_memory_export(self, args: dict, context: dict):
		return await self._scope(context.get("exec_ctx")).export(args, context)


@dataclass(frozen=True)
class MemoryWriteAttributes:
	"""Provenance and classification of a memory write. 记忆写入的来源与分类。"""

	source: str = ""
	fact_type: str = "fact"
	layer: str = MemoryLayer.SEMANTIC
	metadata: dict[str, Any] | None = None


class ScopeMemory:
	def __init__(self, plugin: MemoryPlugin, key: str) -> None:
		self.plugin = plugin
		self.key = key
		self._service = MemoryService(
			policy=MemoryPolicy(dedup_threshold=plugin._dedup_threshold, decay_half_life_days=plugin._decay_half_life)
		)
		self.loaded = False
		self._lock = asyncio.Lock()
		self._pending_access: set[str] = set()
		self._stats = {
			"loaded": 0,
			"added": 0,
			"duplicates": 0,
			"deleted": 0,
			"searches": 0,
			"redacted": 0,
			"rejected_sensitive": 0,
			"conflicts": 0,
			"extraction_failures": 0,
		}

	async def add(self, args: dict, context: dict):
		return await self.add_memory_result(
			content=args.get("content", ""),
			importance=args.get("importance", 0.7),
			layer=args.get("layer", MemoryLayer.SEMANTIC),
			fact_type=args.get("fact_type", "fact"),
			exec_ctx=context.get("exec_ctx"),
		)

	async def add_fact(self, args: dict, context: dict):
		return await self.add_memory_result(
			content=args.get("content", ""),
			importance=args.get("importance", 0.7),
			layer=MemoryLayer.SEMANTIC,
			fact_type=args.get("fact_type", "fact"),
			exec_ctx=context.get("exec_ctx"),
		)

	async def add_lesson(self, args: dict, context: dict):
		return await self.add_memory_result(
			content=args.get("content", ""),
			importance=args.get("importance", 0.9),
			layer=MemoryLayer.LESSON,
			fact_type="lesson",
			exec_ctx=context.get("exec_ctx"),
		)

	async def add_memory_result(
		self, content: str, importance: float, layer: str, fact_type: str, exec_ctx: "ExecutionContext | None" = None
	):
		from axc_agent_engine.extensions.tool_output import ToolOutput

		if not content:
			return ToolOutput.error("content 不能为空")
		try:
			layer_value = MemoryLayer(str(layer))
		except ValueError:
			return ToolOutput.error(f"invalid memory layer: {layer}")
		async with self._lock:
			await self._load_memories(exec_ctx)
			sanitized, privacy = self.plugin._privacy_policy.sanitize(content)
			if privacy["rejected"]:
				return ToolOutput.error("memory rejected by sensitive content policy")
			if self._is_duplicate(sanitized):
				self._stats["duplicates"] += 1
				self._sync_metadata(exec_ctx)
				return ToolOutput.json_output({"status": "duplicate", "message": "记忆已存在"})
			conflict = self._find_conflict(sanitized, fact_type, str(layer_value))
			await self._add_memory(
				content=content,
				importance=importance,
				exec_ctx=exec_ctx,
				attributes=MemoryWriteAttributes(fact_type=fact_type, layer=layer_value, metadata={"manual": True}),
			)
		payload = {
			"status": "ok",
			"message": "记忆已添加",
			"layer": str(layer_value),
			"fact_type": fact_type,
			"redacted": privacy["redacted"],
			"conflict": bool(conflict),
			"conflict_with": conflict["id"] if conflict else "",
		}
		return ToolOutput.json_output(
			payload,
			summary=f"记忆已添加到 {layer_value}",
		)

	async def search(self, args: dict, context: dict):
		from axc_agent_engine.extensions.tool_output import ToolOutput

		exec_ctx = context.get("exec_ctx")
		query = str(args.get("query", ""))
		layer = args.get("layer")
		top_k = bounded_int(args.get("top_k", 5), 1, 50)
		async with self._lock:
			await self._load_memories(exec_ctx)
			items = self._service.retrieve(query, layer=layer, top_k=top_k)
			self._stats["searches"] += 1
			await self._persist_memories([item.id for item in items])
			self._sync_metadata(exec_ctx)
		memories = [_public_memory(item.to_dict()) for item in items]
		return ToolOutput(
			content={"memories": memories, "query": query},
			content_type="json",
			summary=f"找到 {len(items)} 条记忆",
			llm_view=_memory_search_llm_view(query, memories),
		)

	async def list_memories(self, args: dict, context: dict):
		from axc_agent_engine.extensions.tool_output import ToolOutput

		exec_ctx = context.get("exec_ctx")
		layer = args.get("layer")
		limit = bounded_int(args.get("limit", 20), 1, 200)
		async with self._lock:
			await self._load_memories(exec_ctx)
			items = [item for item in self._service.items if not layer or item.layer == str(layer)]
			items.sort(key=lambda item: item.created_at, reverse=True)
			self._sync_metadata(exec_ctx)
		return ToolOutput.json_output(
			{"memories": [_public_memory(item.to_dict()) for item in items[:limit]], "count": len(items)},
			summary=f"列出 {min(len(items), limit)} 条记忆",
		)

	async def delete(self, args: dict, context: dict):
		from axc_agent_engine.extensions.tool_output import ToolOutput

		exec_ctx = context.get("exec_ctx")
		mem_id = str(args.get("id", ""))
		if not mem_id:
			return ToolOutput.error("id 不能为空")
		async with self._lock:
			await self._load_memories(exec_ctx)
			deleted = any(item.id == mem_id for item in self._service.items)
			if deleted:
				await self.plugin._repository.delete_memories(self.key, [mem_id])
				self._service.items = [item for item in self._service.items if item.id != mem_id]
				self._stats["deleted"] += 1
				await self._audit_memory(
					exec_ctx, "deleted", mem_id, capability="memory_delete", risk_level="dangerous"
				)
			self._sync_metadata(exec_ctx)
		return ToolOutput.json_output(
			{"deleted": deleted, "id": mem_id}, summary="记忆已删除" if deleted else "记忆不存在"
		)

	async def export(self, args: dict, context: dict):
		from axc_agent_engine.extensions.tool_output import ToolOutput

		exec_ctx = context.get("exec_ctx")
		layer = args.get("layer")
		async with self._lock:
			await self._load_memories(exec_ctx)
			memories = [
				_public_memory(item) for item in self._service.dump() if not layer or item.get("layer") == str(layer)
			]
			self._sync_metadata(exec_ctx)
		return ToolOutput.json_output(
			{"memories": memories, "count": len(memories)}, summary=f"导出 {len(memories)} 条记忆"
		)

	def snapshot_records(self) -> list[dict]:
		return self._service.dump()

	async def restore_records(self, records: list[dict]) -> None:
		async with self._lock:
			for item in records:
				item["metadata"]["scope"] = self.key
				await self.plugin._repository.save_memory(self.key, item)
			self._service.load(records)
			self.loaded = True

	async def _load_memories(self, exec_ctx: "ExecutionContext | None" = None) -> None:
		if not self.loaded:
			records = await self.plugin._repository.load_scope(self.key)
			self._service.load(records)
			self.loaded = True
			self._stats["loaded"] = len(records)
		self._sync_metadata(exec_ctx)

	async def on_execution_start(self, exec_ctx: "ExecutionContext") -> None:
		async with self._lock:
			await self._load_memories(exec_ctx)

	def inject_context(self, exec_ctx: "ExecutionContext", topic: str) -> str:
		before = _access_snapshot(self._service.dump())
		context = self._service.build_context(topic, budget_chars=self.plugin._context_budget)
		self._pending_access.update(_changed_access_ids(before, self._service.dump()))
		self._sync_metadata(exec_ctx)
		return context

	async def on_round_end(
		self, exec_ctx: "ExecutionContext", user_message: str, assistant_message: str, tool_calls: list[dict]
	) -> None:
		"""Extract facts with the utility model after a round. 每轮结束后使用辅助模型提取事实。"""
		if not self.plugin._auto_extract or (not user_message and not assistant_message):
			return
		conversation = ""
		if user_message:
			conversation += f"用户: {user_message}\n"
		if assistant_message:
			conversation += f"助手: {assistant_message}\n"
		utility_model = self.plugin._plugin_ctx.utility_model
		if utility_model is None:
			raise ValueError("Automatic memory extraction requires a utility model")
		async with self._lock:
			await self._extract_with_llm(conversation, utility_model, exec_ctx)

	async def on_execution_end(self, exec_ctx: "ExecutionContext") -> None:
		"""Expire stale low-scoring memories at the end of a run. 执行结束时做记忆衰减 — 移除过期低分记忆"""
		async with self._lock:
			await self._execution_end_locked(exec_ctx)
			if self._pending_access:
				await self._persist_memories(list(self._pending_access))
				self._pending_access.clear()

	async def _execution_end_locked(self, exec_ctx: "ExecutionContext") -> None:

		await self._load_memories(exec_ctx)
		if not self._service.dump():
			return
		self.loaded = self.plugin._repository.store is None
		expired_ids = self._service.remove_decayed(threshold=0.05)
		if self.plugin._ttl_days > 0:
			expired_ids = list(set(expired_ids) | set(self._ttl_expired_ids()))
		if expired_ids:
			await self.plugin._repository.delete_memories(self.key, expired_ids)
			self._stats["deleted"] += len(expired_ids)
			self._sync_metadata(exec_ctx)
			logger.info(f"[memory] Decay removed {len(expired_ids)} memories")
		self.loaded = True

	async def _extract_with_llm(self, conversation: str, llm: Any, exec_ctx: "ExecutionContext | None" = None) -> None:

		async def on_failure(e: Exception) -> None:
			self._stats["extraction_failures"] += 1
			self._sync_metadata(exec_ctx)
			logger.warning(f"[memory] LLM fact extraction failed: {e}")

		await self.plugin._extraction_service.extract_with_llm(
			conversation=conversation,
			llm=llm,
			exec_ctx=exec_ctx,
			callbacks=MemoryExtractionCallbacks(
				add_memory=self._add_memory,
				is_duplicate=self._is_duplicate,
				on_failure=on_failure,
			),
		)

	async def _add_memory(
		self,
		content: str,
		importance: float,
		*,
		exec_ctx: "ExecutionContext | None" = None,
		attributes: MemoryWriteAttributes | None = None,
	) -> None:
		"""Add a memory record. 添加一条记忆"""
		attributes = attributes if attributes is not None else MemoryWriteAttributes()
		sanitized, privacy = self.plugin._privacy_policy.sanitize(content)
		if privacy["rejected"]:
			self._stats["rejected_sensitive"] += 1
			self._sync_metadata(exec_ctx)
			return
		if privacy["redacted"]:
			self._stats["redacted"] += 1
		conflict = self._find_conflict(sanitized, attributes.fact_type, str(attributes.layer))
		item_metadata = dict(attributes.metadata or {})
		item_metadata.update(
			{
				"scope": self.key,
				"privacy": privacy,
				"conflict_with": conflict["id"] if conflict else "",
			}
		)
		if conflict:
			self._stats["conflicts"] += 1
		item = self._service.add(
			content=sanitized,
			source=attributes.source,
			metadata=item_metadata,
			attributes=MemoryAttributes(layer=attributes.layer, fact_type=attributes.fact_type, importance=importance),
		)
		mem = item.to_dict()

		self.loaded = self.plugin._repository.store is None
		removed_ids = self._enforce_capacity()
		if removed_ids:
			await self.plugin._repository.delete_memories(self.key, removed_ids)
		if mem["id"] not in removed_ids:
			await self.plugin._repository.save_memory(self.key, mem)
			self._stats["added"] += 1
			await self._audit_memory(exec_ctx, "added", mem["id"], capability="memory_write", risk_level="moderate")
		self.loaded = True
		self._sync_metadata(exec_ctx)

	def _is_duplicate(self, content: str) -> bool:
		"""Deduplicate using character similarity. 简单去重：字符级相似度"""

		return self._service.find_duplicate(content) is not None

	def _find_conflict(self, content: str, fact_type: str, layer: str) -> dict | None:
		if not fact_type:
			return None
		negative = _is_negative_fact(content)
		for item in self._service.dump():
			if item.get("layer") != layer or item.get("fact_type") != fact_type:
				continue
			if (
				_is_negative_fact(item.get("content", "")) != negative
				and char_similarity(_normalize_fact_text(content), _normalize_fact_text(item.get("content", ""))) >= 0.4
			):
				return item
		return None

	def _ttl_expired_ids(self) -> list[str]:
		if self.plugin._ttl_days <= 0:
			return []
		cutoff = datetime.now(UTC) - timedelta(days=self.plugin._ttl_days)
		expired = []
		for item in self._service.items:
			if item.layer in (MemoryLayer.IDENTITY, MemoryLayer.LESSON):
				continue
			created = datetime.fromisoformat(item.created_at)
			if created < cutoff:
				expired.append(item.id)
		if expired:
			self._service.items = [item for item in self._service.items if item.id not in set(expired)]

		return expired

	def _enforce_capacity(self) -> list[str]:
		if self.plugin._max_memories <= 0 or len(self._service.items) <= self.plugin._max_memories:
			return []
		items = sorted(self._service.items, key=lambda item: (item.importance, item.decay_score, item.created_at))
		remove_ids = {item.id for item in items[: len(items) - self.plugin._max_memories]}
		self._service.items = [item for item in self._service.items if item.id not in remove_ids]

		return list(remove_ids)

	async def _persist_memories(self, ids: list[str]) -> None:
		self.loaded = self.plugin._repository.store is None
		await self.plugin._repository.persist_memories(self.key, self._service.dump(), ids)
		self.loaded = True

	async def _audit_memory(
		self, exec_ctx: "ExecutionContext | None", action: str, memory_id: str, capability: str, risk_level: str
	) -> None:
		if not exec_ctx or exec_ctx.services.audit_sink is None:
			return
		from axc_agent_engine.extensions.audit import AuditEvent

		metadata = exec_ctx.state.metadata
		await exec_ctx.services.audit_sink.record(
			AuditEvent(
				type=f"memory_{action}",
				actor=str(metadata.get("user_id") or metadata.get("agent_name") or ""),
				session_id=str(metadata.get("session_id") or ""),
				tool_name="memory",
				capability=capability,
				risk_level=risk_level,
				metadata={"memory_id": memory_id, "scope": self.key},
			)
		)

	def _sync_metadata(self, exec_ctx: "ExecutionContext | None") -> None:
		if not exec_ctx:
			return
		exec_ctx.state.metadata["memory"] = {
			"scope": self.key,
			"count": len(self._service.items),
			"stats": dict(self._stats),
			"layers": _layer_counts(self._service.dump()),
		}


def _access_snapshot(memories: list[dict]) -> dict[str, tuple[str, int]]:
	return {
		str(item.get("id")): (str(item.get("last_accessed_at") or ""), int(item.get("access_count", 0) or 0))
		for item in memories
	}


def _changed_access_ids(before: dict[str, tuple[str, int]], after: list[dict]) -> list[str]:
	changed: list[str] = []
	for item in after:
		mem_id = str(item.get("id"))
		current = (str(item.get("last_accessed_at") or ""), int(item.get("access_count", 0) or 0))
		if before.get(mem_id) != current:
			changed.append(mem_id)
	return changed


def _public_memory(item: dict) -> dict:
	return {
		"id": item.get("id", ""),
		"layer": item.get("layer", ""),
		"content": item.get("content", ""),
		"fact_type": item.get("fact_type", ""),
		"importance": item.get("importance", 0.0),
		"confidence": item.get("confidence", 0.0),
		"source": item.get("source", ""),
		"created_at": item.get("created_at", ""),
		"last_accessed_at": item.get("last_accessed_at", ""),
		"access_count": item.get("access_count", 0),
		"metadata": item.get("metadata", {}),
	}


def _memory_search_llm_view(query: str, memories: list[dict]) -> str:
	if not memories:
		return f"Memory search\nQuery: {query}\nMemories: none"
	lines = [f"Memory search\nQuery: {query}", f"Memories: {len(memories)}"]
	for index, item in enumerate(memories, start=1):
		layer = item.get("layer", "")
		importance = item.get("importance", "")
		fact_type = item.get("fact_type", "")
		content = str(item.get("content", "")).strip()
		header = f"{index}. layer={layer}"
		if fact_type:
			header += f" type={fact_type}"
		if importance != "":
			header += f" importance={importance}"
		lines.append(header)
		if content:
			lines.append(f"   {content}")
	return "\n".join(lines)


def _layer_counts(memories: list[dict]) -> dict[str, int]:
	counts: dict[str, int] = {}
	for item in memories:
		layer = str(item.get("layer", ""))
		counts[layer] = counts.get(layer, 0) + 1
	return counts


def _is_negative_fact(content: str) -> bool:
	text = str(content).lower()
	return any(
		marker in text for marker in (" not ", " never ", " dislike", " don't ", "doesn't", "不", "没有", "讨厌")
	)


def _normalize_fact_text(content: str) -> str:
	text = str(content).lower()
	for marker in (" not ", " never ", " dislike", " don't ", "doesn't", "不", "没有", "讨厌"):
		text = text.replace(marker, " ")
	return " ".join(text.split())

"""In-memory storage implementations — zero external dependencies, ready to use.

NOTE: InMemoryVectorStore uses linear scan O(n) for search.
Suitable for up to ~1000 entries. For production use, inject an external VectorStore.
无需外部依赖的内存存储实现。"""

from __future__ import annotations

import asyncio
import math
import time
import uuid
from collections import OrderedDict
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from typing import Any

from axc_agent_engine.extensions.errors import (
	ExecutionTimeoutError,
	InvalidArgumentError,
	NotFoundError,
	StateConflictError,
)
from axc_agent_engine.extensions.run_request import require_identifier
from axc_agent_engine.extensions.storage import VectorSearchMatch
from axc_agent_engine.utils.math_utils import cosine_similarity


class InMemoryKVStore:
	"""Dict-based in-memory KV store with optional TTL and capacity limit. 支持有效期和容量限制的内存键值存储。"""

	def __init__(self, max_size: int = 10000, *, ttl_seconds: float | None = None) -> None:
		if type(max_size) is not int or max_size <= 0:
			raise InvalidArgumentError(f"max_size must be a positive integer: {max_size!r}")
		if ttl_seconds is not None and (
			type(ttl_seconds) not in (int, float) or not math.isfinite(ttl_seconds) or ttl_seconds <= 0
		):
			raise InvalidArgumentError(f"ttl_seconds must be positive and finite or None: {ttl_seconds!r}")
		self._data: OrderedDict[str, tuple[dict[str, Any], float]] = OrderedDict()
		self._max_size = max_size
		self._ttl = ttl_seconds
		self._lock = asyncio.Lock()

	async def get_value(self, key: str) -> dict[str, Any]:
		"""Return a value or raise NotFoundError; refresh LRU. 返回值或抛缺失异常，并刷新最近访问顺序。"""
		value = await self.find_value(key)
		if value is None:
			raise NotFoundError(f"KV key {key!r} does not exist or has expired")
		return value

	async def find_value(self, key: str) -> dict[str, Any] | None:
		"""Return None for absent/expired keys; refresh LRU. 不存在或过期时返回 None，否则刷新访问顺序。"""
		require_identifier(key, "KV key")
		async with self._lock:
			entry = self._data.get(key)
			if entry is None:
				return None
			value, ts = entry
			if self._ttl is not None and time.time() - ts >= self._ttl:
				del self._data[key]
				return None
			self._data.move_to_end(key)
			return value

	async def set_value(self, key: str, value: dict[str, Any]) -> None:
		"""Replace a value and restart its TTL; evict oldest at capacity. 替换值、重计有效期，满容量时逐出最旧项。"""
		require_identifier(key, "KV key")
		async with self._lock:
			self._data[key] = (value, time.time())
			self._data.move_to_end(key)
			while len(self._data) > self._max_size:
				self._data.popitem(last=False)

	async def delete_value(self, key: str) -> None:
		"""Delete a key; raise NotFoundError if absent/expired. 删除键，不存在或过期时抛缺失异常。"""
		require_identifier(key, "KV key")
		async with self._lock:
			entry = self._data.pop(key, None)
			if entry is None or (self._ttl is not None and time.time() - entry[1] >= self._ttl):
				raise NotFoundError(f"KV key {key!r} does not exist or has expired")

	async def list_keys(self, prefix: str | None = None) -> list[str]:
		"""List live keys, optionally by prefix; prune expiry. 列出有效键，可指定前缀，并移除过期项。"""
		if prefix is not None:
			require_identifier(prefix, "KV prefix")
		async with self._lock:
			now = time.time()
			keys = []
			for k, (_, ts) in list(self._data.items()):
				if self._ttl is not None and now - ts >= self._ttl:
					del self._data[k]
					continue
				if prefix is None or k.startswith(prefix):
					keys.append(k)
			return keys


class InMemoryMessagePersistence:
	"""Scope-isolated in-memory message persistence with capacity limit.
	中文：按内部作用域隔离且带容量限制的内存会话持久化。"""

	def __init__(self, max_sessions: int = 1000) -> None:
		_positive_capacity(max_sessions, "max_sessions")
		self._store: OrderedDict[tuple[str, str], list[dict[str, Any]]] = OrderedDict()
		self._max_sessions = max_sessions
		self._lock = asyncio.Lock()

	async def save(self, scope_id: str, session_id: str, messages: list[dict[str, Any]]) -> None:
		async with self._lock:
			key = (scope_id, session_id)
			self._store[key] = list(messages)
			self._store.move_to_end(key)
			while len(self._store) > self._max_sessions:
				self._store.popitem(last=False)

	async def load(self, scope_id: str, session_id: str) -> list[dict[str, Any]]:
		async with self._lock:
			return list(self._store.get((scope_id, session_id), []))

	async def delete(self, scope_id: str, session_id: str) -> None:
		async with self._lock:
			self._store.pop((scope_id, session_id), None)

	async def clear(self, scope_id: str) -> None:
		async with self._lock:
			keys = [key for key in self._store if key[0] == scope_id]
			for key in keys:
				del self._store[key]


class InMemorySpanStore:
	"""List-based in-memory span store with capacity limit. 有容量限制的内存链路跨度列表。"""

	def __init__(self, max_spans: int = 50000) -> None:
		_positive_capacity(max_spans, "max_spans")
		self._spans: list[dict[str, Any]] = []
		self._max_spans = max_spans
		self._lock = asyncio.Lock()

	async def save_span(self, span: dict[str, Any]) -> None:
		async with self._lock:
			self._spans.append(span)
			if len(self._spans) > self._max_spans:
				self._spans = self._spans[-self._max_spans :]

	async def query_by_trace(self, trace_id: str) -> list[dict[str, Any]]:
		async with self._lock:
			return [s for s in self._spans if s.get("trace_id") == trace_id]

	async def query_by_session(self, session_id: str, limit: int = 50) -> list[dict[str, Any]]:
		_positive_capacity(limit, "span limit")
		async with self._lock:
			results = [s for s in self._spans if s.get("session_id") == session_id]
			return results[-limit:]


class InMemoryVectorStore:
	"""Cosine-similarity based in-memory vector store with capacity limit.

		NOTE: Linear scan O(n). Suitable for up to ~1000 entries.
		For production, inject an external VectorStore implementation.

	有容量限制的余弦相似度内存向量存储。"""

	def __init__(self, max_entries: int = 1000) -> None:
		_positive_capacity(max_entries, "max_entries")
		self._entries: list[dict[str, Any]] = []
		self._max_entries = max_entries
		self._lock = asyncio.Lock()

	async def add(self, texts: list[str], embeddings: list[list[float]], metadata: list[dict[str, Any]]) -> list[str]:
		if not len(texts) == len(embeddings) == len(metadata):
			raise InvalidArgumentError("Vector texts, embeddings and metadata must have equal lengths")
		async with self._lock:
			ids = []
			for text, emb, meta in zip(texts, embeddings, metadata):
				entry_id = uuid.uuid4().hex[:12]
				self._entries.append({"id": entry_id, "text": text, "embedding": emb, "metadata": meta})
				ids.append(entry_id)
			# Evict oldest if over capacity 超出容量时移除最早的记录。
			if len(self._entries) > self._max_entries:
				self._entries = self._entries[-self._max_entries :]
			return ids

	async def search(self, embedding: list[float], top_k: int = 5) -> list[VectorSearchMatch]:
		_positive_capacity(top_k, "vector top_k")
		async with self._lock:
			scored = []
			for entry in self._entries:
				sim = cosine_similarity(embedding, entry["embedding"])
				scored.append((sim, entry))
			scored.sort(key=lambda x: x[0], reverse=True)
			return [
				{"id": e["id"], "text": e["text"], "score": s, "metadata": e["metadata"]}
				for s, e in scored[:top_k]
				if s > 0
			]

	async def delete(self, ids: list[str]) -> None:
		async with self._lock:
			id_set = set(ids)
			self._entries = [e for e in self._entries if e["id"] not in id_set]


class InMemoryMessageBus:
	"""asyncio.Queue-based in-memory message bus with graceful shutdown. 基于异步队列并支持有序关闭的内存消息总线。"""

	def __init__(self, *, idle_timeout_seconds: float | None = None) -> None:
		self._channels: dict[str, list[asyncio.Queue]] = {}
		self._closed = False
		_positive_timeout(idle_timeout_seconds, "idle_timeout_seconds")
		self._idle_timeout = idle_timeout_seconds

	@contextmanager
	def _listen(self, channel: str) -> Iterator[asyncio.Queue]:
		queue: asyncio.Queue = asyncio.Queue()
		listeners = self._channels.setdefault(channel, [])
		listeners.append(queue)
		try:
			yield queue
		finally:
			listeners.remove(queue)
			if not listeners:
				del self._channels[channel]

	async def publish(self, channel: str, message: dict[str, Any]) -> None:
		require_identifier(channel, "message channel")
		if self._closed:
			raise StateConflictError(f"Message bus is closed: {channel!r}")
		for queue in self._channels.get(channel, ()):
			queue.put_nowait(message)

	async def subscribe(self, channel: str) -> AsyncIterator[dict[str, Any]]:
		require_identifier(channel, "message channel")
		if self._closed:
			raise StateConflictError(f"Message bus is closed: {channel!r}")
		with self._listen(channel) as queue:
			while not self._closed:
				try:
					async with asyncio.timeout(self._idle_timeout):
						message = await queue.get()
				except TimeoutError:
					return
				if message is None:
					return
				yield message

	async def close(self) -> None:
		"""Wake idle readers and pending requests. 唤醒空闲订阅和等待回复的请求。"""
		if not self._closed:
			self._closed = True
			for listeners in self._channels.values():
				for queue in listeners:
					queue.put_nowait(None)

	async def request(self, channel: str, message: dict[str, Any], timeout: float = 30) -> dict[str, Any]:
		require_identifier(channel, "message channel")
		_positive_timeout(timeout, "request timeout")
		if self._closed:
			raise StateConflictError(f"Message bus is closed: {channel!r}")
		reply_channel = f"_reply_{uuid.uuid4().hex}"
		with self._listen(reply_channel) as queue:
			await self.publish(channel, {**message, "_reply_to": reply_channel})
			try:
				async with asyncio.timeout(timeout):
					reply = await queue.get()
			except TimeoutError as exc:
				raise ExecutionTimeoutError(f"Message request on {channel!r} exceeded {timeout} seconds") from exc
			if reply is None:
				raise StateConflictError(f"Message bus is closed: {channel!r}")
			return reply


def _positive_capacity(value: int, name: str) -> None:
	if type(value) is not int or value <= 0:
		raise InvalidArgumentError(f"{name} must be a positive integer: {value!r}")


def _positive_timeout(value: float | None, name: str) -> None:
	if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value <= 0):
		raise InvalidArgumentError(f"{name} must be positive and finite or None: {value!r}")

"""Compression boundary persistence. 压缩边界的持久化接口。"""

from __future__ import annotations

import time
from copy import deepcopy
from dataclasses import asdict, field
from typing import Any, Protocol, runtime_checkable
from urllib.parse import quote

from pydantic import ConfigDict
from pydantic.dataclasses import dataclass

from axc_agent_engine.extensions.errors import NotFoundError


@dataclass(config=ConfigDict(strict=True, extra="forbid"))
class CompressionBoundary:
	"""Persistent summary boundary for one agent/session. 一个 Agent 会话的持久化摘要边界。"""

	agent_name: str
	session_id: str
	summary: str = ""
	round_count: int = 0
	rounds_covered: int = 0
	last_message_index: int = 0
	buffer: list[str] = field(default_factory=list)
	file_cache: list[dict[str, Any]] = field(default_factory=list)
	tool_summaries: list[str] = field(default_factory=list)
	durable_results: list[str] = field(default_factory=list)
	updated_at: float = field(default_factory=time.time)

	def to_dict(self) -> dict[str, Any]:
		return asdict(self)

	@classmethod
	def from_dict(cls, data: dict[str, Any]) -> CompressionBoundary:
		return cls(**data)


@runtime_checkable
class CompressionBoundaryStore(Protocol):
	async def load(self, agent_name: str, session_id: str) -> CompressionBoundary | None: ...
	async def save(self, boundary: CompressionBoundary) -> None: ...
	async def delete(self, agent_name: str, session_id: str) -> None: ...
	async def clear(self, agent_name: str) -> None: ...


class InMemoryCompressionBoundaryStore:
	"""In-memory compression boundary storage. 压缩边界内存存储。"""

	def __init__(self) -> None:
		self._items: dict[tuple[str, str], CompressionBoundary] = {}

	async def load(self, agent_name: str, session_id: str) -> CompressionBoundary | None:
		item = self._items.get((agent_name, session_id))
		return deepcopy(item)

	async def save(self, boundary: CompressionBoundary) -> None:
		boundary.updated_at = time.time()
		self._items[(boundary.agent_name, boundary.session_id)] = deepcopy(boundary)

	async def delete(self, agent_name: str, session_id: str) -> None:
		self._items.pop((agent_name, session_id), None)

	async def clear(self, agent_name: str) -> None:
		for key in list(self._items):
			if key[0] == agent_name:
				del self._items[key]


class KVCompressionBoundaryStore:
	"""CompressionBoundaryStore backed by the generic KVStore protocol. 使用 KVStore 持久化压缩边界。"""

	def __init__(self, kv_store: Any, prefix: str = "compress:boundary:") -> None:
		if kv_store is None:
			raise ValueError("KVCompressionBoundaryStore requires a KV store")
		self.kv_store = kv_store
		self.prefix = prefix

	async def load(self, agent_name: str, session_id: str) -> CompressionBoundary | None:
		data = await self.kv_store.find_value(self._key(agent_name, session_id))
		if data is None:
			return None
		boundary = CompressionBoundary.from_dict(data)
		if (boundary.agent_name, boundary.session_id) != (agent_name, session_id):
			raise ValueError("Compression boundary belongs to another agent or session")
		return boundary

	async def save(self, boundary: CompressionBoundary) -> None:
		key = self._key(boundary.agent_name, boundary.session_id)
		boundary.updated_at = time.time()
		await self.kv_store.set_value(key, boundary.to_dict())

	async def delete(self, agent_name: str, session_id: str) -> None:
		try:
			await self.kv_store.delete_value(self._key(agent_name, session_id))
		except NotFoundError:
			pass

	async def clear(self, agent_name: str) -> None:
		for key in await self.kv_store.list_keys(f"v2:{self.prefix}{quote(agent_name, safe='')}:"):
			await self.kv_store.delete_value(key)

	def _key(self, agent_name: str, session_id: str) -> str:
		if not session_id:
			raise ValueError("Persistent compression boundary requires a session ID")
		return f"v2:{self.prefix}{quote(agent_name, safe='')}:{quote(session_id, safe='')}"

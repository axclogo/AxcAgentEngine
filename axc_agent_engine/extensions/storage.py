"""Storage protocols used by the engine without requiring external
storage dependencies.
存储 Protocol 定义 — 引擎零外部存储依赖。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Protocol, TypedDict, runtime_checkable

from axc_agent_engine.extensions.artifacts import ArtifactStore
from axc_agent_engine.extensions.audit import AuditSink
from axc_agent_engine.extensions.checkpoint import CheckpointStore

__all__ = [
	"ArtifactStore",
	"AuditSink",
	"CheckpointStore",
	"KVStore",
	"MessageBus",
	"MessagePersistence",
	"SpanStore",
	"VectorSearchMatch",
	"VectorStore",
]


@runtime_checkable
class KVStore(Protocol):
	"""Generic key-value storage protocol.
	通用键值存储。"""

	async def get_value(self, key: str) -> dict[str, Any]: ...
	async def find_value(self, key: str) -> dict[str, Any] | None: ...
	async def set_value(self, key: str, value: dict[str, Any]) -> None: ...
	async def delete_value(self, key: str) -> None: ...
	async def list_keys(self, prefix: str | None = None) -> list[str]: ...


@runtime_checkable
class MessagePersistence(Protocol):
	"""Session message persistence isolated by an internal scope ID.
	按内部作用域隔离的会话消息持久化。"""

	async def save(self, scope_id: str, session_id: str, messages: list[dict[str, Any]]) -> None: ...
	async def load(self, scope_id: str, session_id: str) -> list[dict[str, Any]]: ...
	async def delete(self, scope_id: str, session_id: str) -> None: ...
	async def clear(self, scope_id: str) -> None: ...


@runtime_checkable
class SpanStore(Protocol):
	"""Trace span storage protocol.
	链路追踪 span 存储。"""

	async def save_span(self, span: dict[str, Any]) -> None: ...
	async def query_by_trace(self, trace_id: str) -> list[dict[str, Any]]: ...
	async def query_by_session(self, session_id: str, limit: int = 50) -> list[dict[str, Any]]: ...


class VectorSearchMatch(TypedDict):
	"""One similarity result with user-owned metadata. 单条相似度结果，metadata 字段由宿主定义。"""

	id: str
	text: str
	score: float
	metadata: dict[str, Any]


@runtime_checkable
class VectorStore(Protocol):
	"""Vector storage protocol.
	向量存储接口。"""

	async def add(
		self, texts: list[str], embeddings: list[list[float]], metadata: list[dict[str, Any]]
	) -> list[str]: ...
	async def search(self, embedding: list[float], top_k: int = 5) -> list[VectorSearchMatch]: ...
	async def delete(self, ids: list[str]) -> None: ...


@runtime_checkable
class MessageBus(Protocol):
	"""Agent 间异步通信。

	English: Asynchronous message bus protocol between agents.
	"""

	async def publish(self, channel: str, message: dict[str, Any]) -> None: ...
	async def subscribe(self, channel: str) -> AsyncIterator[dict[str, Any]]: ...
	async def request(self, channel: str, message: dict[str, Any], timeout: float = 30) -> dict[str, Any]: ...

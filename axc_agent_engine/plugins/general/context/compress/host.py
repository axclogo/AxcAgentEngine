"""Host-owned compression persistence and recall contracts. 宿主持有的压缩持久化与召回契约。"""

from collections.abc import Awaitable
from typing import Any, NotRequired, Protocol, TypedDict

from axc_agent_engine.plugins.general.context.compress.context.boundary import (
	CompressionBoundary,
	CompressionBoundaryStore,
	InMemoryCompressionBoundaryStore,
	KVCompressionBoundaryStore,
)


class RecallMatch(TypedDict):
	"""One recalled text with relevance and host scope. 带相关度和宿主范围的召回文本。"""

	text: str
	score: float
	metadata: NotRequired[dict[str, Any]]


class RecallResource(Protocol):
	"""Mounted recall may be synchronous or asynchronous. 挂载召回资源支持同步或异步方法。"""

	def search(self, query: str, *, top_k: int) -> list[RecallMatch] | Awaitable[list[RecallMatch]]: ...
	def add_texts(self, texts: list[str], metadata: list[dict[str, Any]]) -> object: ...


__all__ = [
	"CompressionBoundary",
	"CompressionBoundaryStore",
	"InMemoryCompressionBoundaryStore",
	"KVCompressionBoundaryStore",
	"RecallMatch",
	"RecallResource",
]

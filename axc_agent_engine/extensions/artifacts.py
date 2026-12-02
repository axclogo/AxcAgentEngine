"""Public data contracts and reference implementations. 公共数据契约与参考实现。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from axc_agent_engine.extensions.tool_output import ToolArtifactRef


@dataclass(frozen=True)
class ArtifactRead:
	content: str
	artifact_id: str
	offset: int = 0
	limit: int = 0
	next_offset: int | None = None
	size: int = 0
	eof: bool = True


@dataclass(frozen=True)
class ArtifactSearchMatch:
	line: int
	text: str
	offset: int = 0

	def to_dict(self) -> dict[str, Any]:
		return {"line": self.line, "text": self.text, "offset": self.offset}


@dataclass(frozen=True)
class ArtifactLifetime:
	"""Artifact ownership, retention and expiry. 制品归属、保留与过期策略。"""

	run_id: str = ""
	durable: bool = False
	expires_at: float | None = None


@dataclass(frozen=True)
class ArtifactStats:
	entries: int
	inline_bytes: int
	max_entries: int | None
	max_bytes: int | None
	default_ttl_seconds: float | None


@dataclass(frozen=True)
class ArtifactCollectionResult:
	deleted: int
	stats: ArtifactStats


@runtime_checkable
class ArtifactStore(Protocol):
	"""Artifact backend owned by the host or by the default in-memory backend.
	中文：由宿主或默认内存后端实现的 artifact 存储边界。"""

	async def write_text(
		self,
		content: str,
		metadata: dict[str, Any] | None = None,
		*,
		kind: str = "text",
		lifetime: ArtifactLifetime | None = None,
	) -> ToolArtifactRef: ...

	async def write_bytes(
		self,
		content: bytes,
		metadata: dict[str, Any] | None = None,
		*,
		kind: str = "binary",
		lifetime: ArtifactLifetime | None = None,
	) -> ToolArtifactRef: ...

	async def register_file(
		self,
		path: str,
		metadata: dict[str, Any] | None = None,
		*,
		kind: str = "file",
		lifetime: ArtifactLifetime | None = None,
	) -> ToolArtifactRef: ...

	async def read_artifact(self, artifact_id: str, offset: int = 0, limit: int = 4000) -> ArtifactRead: ...
	async def read_artifact_page(self, artifact_id: str, page: int = 1, page_size: int = 4000) -> ArtifactRead: ...
	async def search_artifact(
		self, artifact_id: str, query: str, max_results: int = 20
	) -> list[ArtifactSearchMatch]: ...
	async def find_artifact(self, artifact_id: str) -> ToolArtifactRef | None: ...
	async def delete_artifact(self, artifact_id: str) -> None: ...
	async def delete_run_artifacts(self, run_id: str) -> None: ...
	async def collect_garbage(self, now: float | None = None) -> ArtifactCollectionResult: ...

	async def get_artifact(self, artifact_id: str) -> ToolArtifactRef: ...
	def get_stats(self) -> ArtifactStats: ...

"""Production artifact storage protocol and in-memory backend.
中文：生产级 artifact 存储协议和内存后端。"""

from __future__ import annotations

import asyncio
import math
import os
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from axc_agent_engine.extensions.artifacts import (
	ArtifactCollectionResult,
	ArtifactLifetime,
	ArtifactRead,
	ArtifactSearchMatch,
	ArtifactStats,
)
from axc_agent_engine.extensions.errors import InvalidArgumentError, NotFoundError, StateConflictError
from axc_agent_engine.extensions.run_request import require_identifier
from axc_agent_engine.extensions.tool_output import ToolArtifactRef, generate_artifact_id


@dataclass
class _ArtifactEntry:
	ref: ToolArtifactRef
	source_type: str
	content: str | bytes | None = None
	file_path: str = ""
	created_at: float = field(default_factory=time.time)
	accessed_at: float = field(default_factory=time.time)
	expires_at: float | None = None
	durable: bool = False
	run_id: str = ""


class InMemoryArtifactStore:
	"""Bounded artifact backend for local development and tests.
	中文：用于本地开发和测试的有界 artifact 后端。

		Text and bytes are stored in memory. File artifacts store only a file path
		reference and read/search the file lazily, so registering a 10GB file does
		not copy it into memory.
	中文：文本和字节存入内存；文件 artifact 只保存路径引用，并在读取或搜索时惰性访问文件，因此注册 10GB 文件不会复制到内存。
	"""

	def __init__(
		self,
		max_entries: int | None = 500,
		max_bytes: int | None = 50 * 1024 * 1024,
		default_ttl_seconds: float | None = 3600,
	) -> None:
		for name, value in (("max_entries", max_entries), ("max_bytes", max_bytes)):
			if value is not None:
				self._integer(value, name, 1)
		if default_ttl_seconds is not None and (
			isinstance(default_ttl_seconds, bool)
			or not isinstance(default_ttl_seconds, (int, float))
			or not math.isfinite(default_ttl_seconds)
			or default_ttl_seconds <= 0
		):
			raise InvalidArgumentError("default_ttl_seconds must be finite positive seconds or None")
		self._entries: OrderedDict[str, _ArtifactEntry] = OrderedDict()
		self._max_entries = max_entries
		self._max_bytes = max_bytes
		self._default_ttl_seconds = default_ttl_seconds
		self._total_inline_bytes = 0
		self._lock = asyncio.Lock()

	async def write_text(
		self,
		content: str,
		metadata: dict[str, Any] | None = None,
		*,
		kind: str = "text",
		lifetime: ArtifactLifetime | None = None,
	) -> ToolArtifactRef:
		lifetime = lifetime if lifetime is not None else ArtifactLifetime()
		if not isinstance(content, str):
			raise InvalidArgumentError("content must be text")
		text = content
		size = len(text.encode("utf-8"))
		return await self._put_entry(
			_ArtifactEntry(
				ref=self._ref(
					kind=kind,
					size=size,
					metadata=metadata,
					lifetime=lifetime,
				),
				source_type="text",
				content=text,
				expires_at=self._expires_at(lifetime.durable, lifetime.expires_at),
				durable=lifetime.durable,
				run_id=lifetime.run_id,
			)
		)

	async def write_bytes(
		self,
		content: bytes,
		metadata: dict[str, Any] | None = None,
		*,
		kind: str = "binary",
		lifetime: ArtifactLifetime | None = None,
	) -> ToolArtifactRef:
		lifetime = lifetime if lifetime is not None else ArtifactLifetime()
		if not isinstance(content, bytes):
			raise InvalidArgumentError("content must be bytes")
		payload = content
		return await self._put_entry(
			_ArtifactEntry(
				ref=self._ref(
					kind=kind,
					size=len(payload),
					metadata=metadata,
					lifetime=lifetime,
				),
				source_type="bytes",
				content=payload,
				expires_at=self._expires_at(lifetime.durable, lifetime.expires_at),
				durable=lifetime.durable,
				run_id=lifetime.run_id,
			)
		)

	async def register_file(
		self,
		path: str,
		metadata: dict[str, Any] | None = None,
		*,
		kind: str = "file",
		lifetime: ArtifactLifetime | None = None,
	) -> ToolArtifactRef:
		lifetime = lifetime if lifetime is not None else ArtifactLifetime()
		file_path = str(Path(path).expanduser())
		try:
			size = os.path.getsize(file_path)
		except FileNotFoundError as error:
			raise NotFoundError(f"Artifact source file not found: {file_path}") from error
		meta = {"path": file_path, **dict(metadata or {})}
		return await self._put_entry(
			_ArtifactEntry(
				ref=self._ref(
					kind=kind,
					size=size,
					metadata=meta,
					lifetime=lifetime,
				),
				source_type="file",
				file_path=file_path,
				expires_at=self._expires_at(lifetime.durable, lifetime.expires_at),
				durable=lifetime.durable,
				run_id=lifetime.run_id,
			)
		)

	async def read_artifact(self, artifact_id: str, offset: int = 0, limit: int = 4000) -> ArtifactRead:
		self._integer(offset, "offset", 0)
		self._integer(limit, "limit", 1)
		entry = await self._require_entry(artifact_id)
		payload = self._read_entry(entry, offset, limit)
		next_offset = offset + len(payload)
		eof = len(payload) < limit or next_offset >= entry.ref.size
		return ArtifactRead(
			payload.decode("utf-8", errors="replace"),
			artifact_id,
			offset,
			limit,
			None if eof else next_offset,
			entry.ref.size,
			eof,
		)

	async def read_artifact_page(self, artifact_id: str, page: int = 1, page_size: int = 4000) -> ArtifactRead:
		self._integer(page, "page", 1)
		self._integer(page_size, "page_size", 1)
		return await self.read_artifact(artifact_id, offset=(page - 1) * page_size, limit=page_size)

	async def search_artifact(self, artifact_id: str, query: str, max_results: int = 20) -> list[ArtifactSearchMatch]:
		require_identifier(query, "query")
		self._integer(max_results, "max_results", 1)
		entry = await self._require_entry(artifact_id)
		results: list[ArtifactSearchMatch] = []
		for line_no, line, offset in self._iter_lines(entry):
			if query.lower() in line.lower():
				results.append(ArtifactSearchMatch(line=line_no, text=line, offset=offset))
				if len(results) >= max_results:
					break
		return results

	async def find_artifact(self, artifact_id: str) -> ToolArtifactRef | None:
		entry = await self._entry(artifact_id)
		if entry is None:
			return None
		return ToolArtifactRef.from_dict(entry.ref.to_dict())

	async def get_artifact(self, artifact_id: str) -> ToolArtifactRef:
		entry = await self._require_entry(artifact_id)
		return ToolArtifactRef.from_dict(entry.ref.to_dict())

	async def delete_artifact(self, artifact_id: str) -> None:
		require_identifier(artifact_id, "artifact_id")
		async with self._lock:
			entry = self._entries.get(artifact_id)
			if entry is None or self._is_expired(entry, time.time()):
				raise NotFoundError(f"Artifact not found: {artifact_id}")
			self._delete_unlocked(artifact_id)

	async def delete_run_artifacts(self, run_id: str) -> None:
		require_identifier(run_id, "run_id")
		async with self._lock:
			for artifact_id, entry in list(self._entries.items()):
				if entry.run_id == run_id and not entry.durable:
					self._delete_unlocked(artifact_id)

	async def collect_garbage(self, now: float | None = None) -> ArtifactCollectionResult:
		if now is not None and (isinstance(now, bool) or not isinstance(now, (int, float)) or not math.isfinite(now)):
			raise InvalidArgumentError("now must be a finite timestamp or None")
		async with self._lock:
			before = len(self._entries)
			self._evict_expired(time.time() if now is None else now)
			return ArtifactCollectionResult(before - len(self._entries), self.get_stats())

	def get_stats(self) -> ArtifactStats:
		return ArtifactStats(
			len(self._entries), self._total_inline_bytes, self._max_entries, self._max_bytes, self._default_ttl_seconds
		)

	async def _put_entry(self, entry: _ArtifactEntry) -> ToolArtifactRef:
		async with self._lock:
			self._evict_expired(time.time())
			self._make_room(entry)
			self._entries[entry.ref.id] = entry
			self._entries.move_to_end(entry.ref.id)
			if entry.source_type in {"text", "bytes"}:
				self._total_inline_bytes += entry.ref.size
		return ToolArtifactRef.from_dict(entry.ref.to_dict())

	def _ref(
		self, kind: str, size: int, metadata: dict[str, Any] | None, *, lifetime: ArtifactLifetime
	) -> ToolArtifactRef:
		meta = dict(metadata or {})
		if lifetime.run_id:
			meta["run_id"] = lifetime.run_id
		if lifetime.durable:
			meta["durable"] = True
		actual_expires_at = self._expires_at(lifetime.durable, lifetime.expires_at)
		if actual_expires_at is not None:
			meta["expires_at"] = actual_expires_at
		return ToolArtifactRef(id=generate_artifact_id(), kind=kind, size=size, metadata=meta)

	def _expires_at(self, durable: bool, expires_at: float | None) -> float | None:
		if durable:
			return None
		if expires_at is not None:
			return float(expires_at)
		if self._default_ttl_seconds is None:
			return None
		return time.time() + self._default_ttl_seconds

	async def _entry(self, artifact_id: str) -> _ArtifactEntry | None:
		require_identifier(artifact_id, "artifact_id")
		async with self._lock:
			entry = self._entries.get(artifact_id)
			if entry is None:
				return None
			if self._is_expired(entry, time.time()):
				self._delete_unlocked(artifact_id)
				return None
			entry.accessed_at = time.time()
			self._entries.move_to_end(artifact_id)
			return entry

	async def _require_entry(self, artifact_id: str) -> _ArtifactEntry:
		entry = await self._entry(artifact_id)
		if entry is None:
			raise NotFoundError(f"Artifact not found: {artifact_id}")
		return entry

	def _read_entry(self, entry: _ArtifactEntry, offset: int, limit: int) -> bytes:
		if entry.source_type == "file":
			try:
				with open(entry.file_path, "rb") as source:
					source.seek(offset)
					return source.read(limit)
			except FileNotFoundError as error:
				raise NotFoundError(f"Artifact source file not found: {entry.file_path}") from error
		content = entry.content if isinstance(entry.content, bytes) else (entry.content or "").encode("utf-8")
		return content[offset : offset + limit]

	def _iter_lines(self, entry: _ArtifactEntry):
		if entry.source_type == "file":
			try:
				with open(entry.file_path, "rb") as source:
					offset = 0
					for line_no, raw in enumerate(source, start=1):
						yield line_no, raw.decode("utf-8", errors="replace").rstrip("\n"), offset
						offset += len(raw)
			except FileNotFoundError as error:
				raise NotFoundError(f"Artifact source file not found: {entry.file_path}") from error
			return
		content = entry.content or ""
		if isinstance(content, bytes):
			content = content.decode("utf-8", errors="replace")
		offset = 0
		for line_no, line in enumerate(str(content).splitlines(), start=1):
			yield line_no, line, offset
			offset += len(line.encode("utf-8")) + 1

	def _is_expired(self, entry: _ArtifactEntry, now: float) -> bool:
		return bool(entry.expires_at is not None and now >= entry.expires_at)

	def _evict_expired(self, now: float) -> None:
		for artifact_id, entry in list(self._entries.items()):
			if self._is_expired(entry, now):
				self._delete_unlocked(artifact_id)

	def _make_room(self, incoming: _ArtifactEntry) -> None:
		# Retained records and the new record must fit before any eviction. 先确认保留项和新项能容纳，再淘汰旧项。
		retained = [entry for entry in self._entries.values() if entry.durable]
		incoming_bytes = incoming.ref.size if incoming.source_type != "file" else 0
		retained_bytes = sum(entry.ref.size for entry in retained if entry.source_type != "file")
		if (self._max_entries is not None and len(retained) + 1 > self._max_entries) or (
			self._max_bytes is not None and retained_bytes + incoming_bytes > self._max_bytes
		):
			raise StateConflictError("Artifact capacity cannot accommodate retained records and the new artifact")
		for artifact_id, entry in list(self._entries.items()):
			if not (
				(self._max_entries is not None and len(self._entries) + 1 > self._max_entries)
				or (self._max_bytes is not None and self._total_inline_bytes + incoming_bytes > self._max_bytes)
			):
				break
			if not entry.durable:
				self._delete_unlocked(artifact_id)

	@staticmethod
	def _integer(value: int, name: str, minimum: int) -> None:
		if type(value) is not int or value < minimum:
			raise InvalidArgumentError(f"{name} must be an integer >= {minimum}")

	def _delete_unlocked(self, artifact_id: str) -> None:
		entry = self._entries.pop(artifact_id, None)
		if entry and entry.source_type in {"text", "bytes"}:
			self._total_inline_bytes = max(0, self._total_inline_bytes - entry.ref.size)

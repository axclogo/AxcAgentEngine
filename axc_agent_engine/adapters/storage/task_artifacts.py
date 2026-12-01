"""Explicit immutable task artifact backends. 显式的不可变任务产物后端。"""

import asyncio
import hashlib
import os
import tempfile
from pathlib import Path

from axc_agent_engine.plugins.task_runtime.domain.artifacts import validate_artifact
from axc_agent_engine.plugins.task_runtime.errors import TaskError, TaskErrorCode
from axc_agent_engine.plugins.task_runtime.models import ArtifactRef


class InMemoryTaskArtifactStore:
	def __init__(self, max_bytes: int = 64 * 1024 * 1024) -> None:
		if type(max_bytes) is not int or max_bytes < 1:
			raise ValueError("max_bytes must be positive")
		self._max_bytes = max_bytes
		self._entries: dict[tuple[str, str], bytes] = {}
		self._bytes = 0
		self._lock = asyncio.Lock()

	async def put(self, ref: ArtifactRef, content: bytes) -> None:
		validate_artifact(ref, content)
		async with self._lock:
			key = ref.scope_id, ref.artifact_id
			if key in self._entries:
				validate_artifact(ref, self._entries[key])
				return
			if self._bytes + len(content) > self._max_bytes:
				raise OSError("Task artifact capacity exhausted; referenced content was not evicted")
			self._entries[key] = bytes(content)
			self._bytes += len(content)

	async def read(self, ref: ArtifactRef) -> bytes:
		async with self._lock:
			content = self._entries.get((ref.scope_id, ref.artifact_id))
			if content is None:
				raise TaskError(TaskErrorCode.MISSING_REFERENCE, "Task artifact does not exist")
			validate_artifact(ref, content)
			return content


class FileTaskArtifactStore:
	def __init__(self, root: str | Path) -> None:
		self.root = Path(root).resolve(strict=True)
		if not self.root.is_dir():
			raise ValueError("Artifact root must be an existing host-owned directory")

	async def put(self, ref: ArtifactRef, content: bytes) -> None:
		validate_artifact(ref, content)
		await asyncio.to_thread(self._put, ref, bytes(content))

	async def read(self, ref: ArtifactRef) -> bytes:
		content = await asyncio.to_thread(self._path(ref).read_bytes)
		validate_artifact(ref, content)
		return content

	def _path(self, ref: ArtifactRef) -> Path:
		scope = hashlib.sha256(ref.scope_id.encode()).hexdigest()
		path = self.root / scope / ref.artifact_id
		if not path.resolve().is_relative_to(self.root):
			raise TaskError(TaskErrorCode.FORBIDDEN, "Artifact path escaped the host root")
		return path

	def _put(self, ref: ArtifactRef, content: bytes) -> None:
		path = self._path(ref)
		path.parent.mkdir(exist_ok=True)
		fd, temporary = tempfile.mkstemp(dir=path.parent)
		try:
			with os.fdopen(fd, "wb") as stream:
				stream.write(content)
				stream.flush()
				os.fsync(stream.fileno())
			try:
				os.link(temporary, path)
			except FileExistsError:
				validate_artifact(ref, path.read_bytes())
			directory = os.open(path.parent, os.O_RDONLY)
			try:
				os.fsync(directory)
			finally:
				os.close(directory)
		finally:
			os.unlink(temporary)

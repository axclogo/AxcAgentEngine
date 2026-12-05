"""Persist intent before publishing and never replay an unknown write. 发布前持久化意图，未知写入不重放。"""

import asyncio
import hashlib
import shutil
import tempfile
from pathlib import Path, PurePosixPath
from uuid import uuid4

from axc_agent_engine.extensions.errors import StateConflictError

from .contracts import Publication, Release


def file_hash(path):
	with path.open("rb") as stream:
		return hashlib.file_digest(stream, "sha256").hexdigest()


class ReleaseService:
	def __init__(self, root: Path, publisher, *, allow_publish: bool = False):
		self.root, self.publisher, self.allowed = root.resolve(), publisher, allow_publish
		self.root.mkdir(parents=True, exist_ok=True)
		self._calls: set[asyncio.Task] = set()
		self._busy: set[str] = set()
		self._closed = False
		for path in self.root.glob("*/release.json"):
			record = Release.model_validate_json(path.read_text())
			if record.status == "submitting":
				self._write(record.model_copy(update={"status": "unknown"}))

	def _write(self, record):
		path = self.root / record.id / "release.json"
		temporary = path.with_suffix(".tmp")
		temporary.write_text(record.model_dump_json())
		temporary.replace(path)
		return record

	def read(self, release_id):
		if not release_id.isalnum():
			raise ValueError("Invalid release ID")
		return Release.model_validate_json((self.root / release_id / "release.json").read_text())

	def list_releases(self, after="", limit=100):
		if type(limit) is not int or not 1 <= limit <= 1000:
			raise ValueError("Release page limit must be between 1 and 1000")
		paths = sorted(path for path in self.root.glob("*/release.json") if path.parent.name > after)
		return tuple(self.read(path.parent.name) for path in paths[:limit])

	def prepare(self, request):
		if self._closed:
			raise RuntimeError("Release service closed")
		if len(set(request.files)) != len(request.files) or request.entrypoint not in request.files:
			raise ValueError("Release needs distinct files including its entrypoint")
		root = Path(request.directory).resolve(strict=True)
		identifier = uuid4().hex
		destination = self.root / identifier
		with tempfile.TemporaryDirectory(dir=self.root) as temporary:
			staging = Path(temporary) / "release"
			target = staging / "files"
			target.mkdir(parents=True)
			hashes = _copy_files(root, request.files, target)
			record = Release(
				id=identifier, request=request, files=hashes, directory=str(destination / "files"), status="prepared"
			)
			(staging / "release.json").write_text(record.model_dump_json())
			staging.rename(destination)
		return record

	def _verify(self, record):
		for name, expected in record.files.items():
			if file_hash(Path(record.directory) / name) != expected:
				raise ValueError("Release files changed after preparation")

	async def publish(self, release_id):
		if self._closed or not self.allowed:
			raise PermissionError("Host has not enabled publishing on this active service")
		record = self.read(release_id)
		if record.status != "prepared":
			raise StateConflictError("Publication already attempted; query the original request ID")
		self._verify(record)
		record = self._write(record.model_copy(update={"status": "submitting"}))
		return await self._operation(record, lambda: self.publisher.submit(release_id, record))

	async def _operation(self, record, operation):
		if self._closed:
			raise RuntimeError("Release service closed")
		if record.id in self._busy:
			raise StateConflictError("A publication operation is already active for this release")
		self._busy.add(record.id)
		call = asyncio.current_task()
		assert call is not None
		self._calls.add(call)
		completed = False
		try:
			publication = Publication.model_validate((await operation()).model_dump())
			if publication.status == "ready" and not publication.location:
				raise ValueError("Ready publication must identify its actual destination")
			result = self._write(record.model_copy(update={"publication": publication, "status": publication.status}))
			completed = True
			return result
		finally:
			self._calls.discard(call)
			self._busy.discard(record.id)
			if not completed:
				self._write(record.model_copy(update={"status": "unknown"}))

	async def reconcile(self, release_id):
		record = self.read(release_id)
		if record.status not in {"unknown", "pending"}:
			raise StateConflictError("Only unknown or pending publication can be queried")
		return await self._operation(record, lambda: self.publisher.query(release_id))

	async def cancel(self, release_id):
		record = self.read(release_id)
		if record.status not in {"unknown", "pending"}:
			raise StateConflictError("Only unknown or pending publication can be cancelled")
		return await self._operation(record, lambda: self.publisher.cancel(release_id))

	async def close(self):
		self._closed = True
		calls = tuple(self._calls)
		for call in calls:
			call.cancel()
		results = await asyncio.gather(*calls, return_exceptions=True)
		errors = [
			item for item in results if isinstance(item, BaseException) and not isinstance(item, asyncio.CancelledError)
		]
		if errors:
			raise BaseExceptionGroup("Publication shutdown failed", errors)


def _copy_files(root, files, target):
	hashes = {}
	for name in files:
		path = PurePosixPath(name)
		if name in {"", ".", "AXC-RELEASE.json"}:
			raise ValueError("Reserved release file path")
		if path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name or str(path) != name:
			raise ValueError("Release files must be normalized relative paths")
		source = (root / name).resolve(strict=True)
		if not source.is_relative_to(root) or not source.is_file():
			raise ValueError("Release file is outside its source directory")
		destination = target / name
		destination.parent.mkdir(parents=True, exist_ok=True)
		shutil.copy2(source, destination)
		hashes[name] = file_hash(destination)
	return hashes

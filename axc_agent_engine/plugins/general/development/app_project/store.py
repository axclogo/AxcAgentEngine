"""Explicit source snapshots with content-addressed storage. 显式源码快照与内容寻址存储。"""

import hashlib
import json
import os
import sqlite3
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from axc_agent_engine.extensions.errors import NotFoundError, StateConflictError

from .contracts import CommitRequest, SourceArchive, SourceFile, SourceRevision


def safe_name(name: str) -> str:
	parts = PurePosixPath(name)
	if parts.is_absolute() or ".." in parts.parts or "\\" in name or ":" in name or str(parts) != name:
		raise ValueError(f"Expected a normalized relative file path: {name}")
	if name in {"", ".", "AXC-SOURCE.json"}:
		raise ValueError(f"Reserved file path: {name}")
	return name


def digest(data: bytes) -> str:
	return hashlib.sha256(data).hexdigest()


def revision_digest(record):
	return digest(json.dumps(record.model_dump(exclude={"digest"}), sort_keys=True).encode())


class SQLiteSourceStore:
	def __init__(self, root: Path, *, max_bytes: int = 100_000_000):
		self.root = root.resolve()
		self.root.mkdir(parents=True, exist_ok=True)
		self.blobs = self.root / "blobs"
		self.blobs.mkdir(exist_ok=True)
		if max_bytes <= 0:
			raise ValueError("max_bytes must be positive")
		self.max_bytes = max_bytes
		self._db = sqlite3.connect(self.root / "sources.db", timeout=1)
		self._db.execute("CREATE TABLE IF NOT EXISTS sources(id TEXT, rev INTEGER, body TEXT, PRIMARY KEY(id,rev))")
		self._db.commit()

	def commit(self, request: CommitRequest) -> SourceRevision:
		request = CommitRequest.model_validate(request.model_dump())
		root = Path(request.directory).resolve(strict=True)
		if root == self.root or self.root.is_relative_to(root):
			raise ValueError("Source directory must not include its source store")
		if len(request.files) != len(set(request.files)):
			raise ValueError("Duplicate source paths")
		entries, size = [], 0
		for name in sorted(request.files):
			path = (root / safe_name(name)).resolve(strict=True)
			if not path.is_relative_to(root) or not path.is_file():
				raise ValueError(f"Source outside directory or not a file: {name}")
			with path.open("rb") as stream:
				data = stream.read(self.max_bytes - size + 1)
			size += len(data)
			if size > self.max_bytes:
				raise ValueError("Snapshot exceeds source quota")
			hash_value = digest(data)
			blob = self.blobs / hash_value
			if not blob.exists():
				with tempfile.TemporaryDirectory(dir=self.blobs) as temporary:
					staging = Path(temporary) / "blob"
					staging.write_bytes(data)
					os.replace(staging, blob)
			entries.append(
				SourceFile(path=name, sha256=hash_value, size=len(data), executable=bool(path.stat().st_mode & 64))
			)
		body = {
			"project_id": request.project_id,
			"number": request.expected_revision + 1,
			"engine": request.engine,
			"design": request.design,
			"asset_ids": request.asset_ids,
			"files": tuple(entries),
		}
		encoded = json.dumps({**body, "files": [item.model_dump() for item in entries]}, sort_keys=True).encode()
		record = SourceRevision.model_validate({**body, "digest": digest(encoded)})
		with self._db:
			self._db.execute("BEGIN IMMEDIATE")
			row = self._db.execute("SELECT MAX(rev) FROM sources WHERE id=?", (request.project_id,)).fetchone()
			if (row[0] or 0) != request.expected_revision:
				raise StateConflictError("Source revision changed; reload before committing")
			self._db.execute(
				"INSERT INTO sources VALUES(?,?,?)", (record.project_id, record.number, record.model_dump_json())
			)
		return record

	def read(self, project_id: str, revision: int | None = None) -> SourceRevision:
		query = "SELECT body FROM sources WHERE id=?"
		args = (project_id,) if revision is None else (project_id, revision)
		query += " ORDER BY rev DESC LIMIT 1" if revision is None else " AND rev=?"
		row = self._db.execute(query, args).fetchone()
		if row is None:
			raise NotFoundError(f"Unknown source revision: {project_id}/{revision}")
		return SourceRevision.model_validate_json(row[0])

	def list_projects(self, after="", limit=100):
		if type(limit) is not int or not 1 <= limit <= 1000:
			raise ValueError("Project page limit must be between 1 and 1000")
		rows = self._db.execute(
			"SELECT s.body FROM sources s JOIN "
			"(SELECT id,MAX(rev) rev FROM sources WHERE id>? GROUP BY id) latest "
			"ON s.id=latest.id AND s.rev=latest.rev ORDER BY s.id LIMIT ?",
			(after, limit),
		)
		return tuple(SourceRevision.model_validate_json(row[0]) for row in rows)

	def history(self, project_id: str) -> tuple[int, ...]:
		self.read(project_id)
		return tuple(
			row[0] for row in self._db.execute("SELECT rev FROM sources WHERE id=? ORDER BY rev", (project_id,))
		)

	def _blob(self, entry: SourceFile) -> bytes:
		data = (self.blobs / entry.sha256).read_bytes()
		if len(data) != entry.size or digest(data) != entry.sha256:
			raise ValueError(f"Corrupt source blob: {entry.path}")
		return data

	def checkout(self, project_id: str, revision: int, directory: str) -> SourceRevision:
		record = self.read(project_id, revision)
		self._materialize(record, directory, self._blob)
		return record

	def _materialize(self, record, directory, read):
		destination = Path(directory).absolute()
		if destination.exists() or destination.is_symlink():
			raise FileExistsError(destination)
		destination.parent.mkdir(parents=True, exist_ok=True)
		with tempfile.TemporaryDirectory(dir=destination.parent) as temporary:
			staging = Path(temporary) / "source"
			staging.mkdir()
			for entry in record.files:
				file = staging / safe_name(entry.path)
				file.parent.mkdir(parents=True, exist_ok=True)
				file.write_bytes(read(entry))
				file.chmod(0o755 if entry.executable else 0o644)
			if destination.exists() or destination.is_symlink():
				raise FileExistsError(destination)
			staging.rename(destination)

	def diff(self, project_id: str, before: int, after: int) -> dict[str, tuple[str, ...]]:
		old = {item.path: item for item in self.read(project_id, before).files}
		new = {item.path: item for item in self.read(project_id, after).files}
		return {
			"added": tuple(sorted(new.keys() - old.keys())),
			"removed": tuple(sorted(old.keys() - new.keys())),
			"changed": tuple(sorted(name for name in old.keys() & new.keys() if old[name] != new[name])),
		}

	def archive(self, project_id: str, revision: int, output: str) -> SourceArchive:
		record = self.read(project_id, revision)
		path = Path(output).absolute()
		path.parent.mkdir(parents=True, exist_ok=True)
		try:
			with path.open("xb") as stream, zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
				archive.writestr("AXC-SOURCE.json", record.model_dump_json())
				for entry in record.files:
					archive.writestr(entry.path, self._blob(entry))
		except (ValueError, OSError) as error:
			if not isinstance(error, FileExistsError):
				path.unlink(missing_ok=True)
			raise
		return SourceArchive(path=str(path), sha256=digest(path.read_bytes()), revision=record)

	def unpack(self, archive: str, directory: str) -> SourceRevision:
		with zipfile.ZipFile(archive) as source:
			if sum(item.file_size for item in source.infolist()) > self.max_bytes + 1_000_000:
				raise ValueError("Archive exceeds source quota")
			record = SourceRevision.model_validate_json(source.read("AXC-SOURCE.json"))
			if revision_digest(record) != record.digest:
				raise ValueError("Archive revision metadata digest mismatch")
			expected = {item.path for item in record.files} | {"AXC-SOURCE.json"}
			if len(expected) != len(record.files) + 1:
				raise ValueError("Archive manifest has duplicate or reserved paths")
			if len(source.namelist()) != len(expected) or set(source.namelist()) != expected:
				raise ValueError("Archive entries do not match its manifest")

			def read(entry):
				data = source.read(safe_name(entry.path))
				if len(data) != entry.size or digest(data) != entry.sha256:
					raise ValueError(f"Archive hash mismatch: {entry.path}")
				return data

			self._materialize(record, directory, read)
		return record

	def close(self):
		self._db.close()

"""Immutable media import with searchable metadata. 不可变媒体导入与可搜索元数据。"""

import asyncio
import hashlib
import os
import sqlite3
from uuid import uuid4

from .contracts import AssetImport, AssetRecord


class AssetLibrary:
	def __init__(self, store, processing):
		self._store, self._processing = store, processing
		self._gate, self._closed = asyncio.Lock(), False

	async def import_file(self, request: AssetImport) -> AssetRecord:
		request = AssetImport.model_validate(request.model_dump())
		async with self._gate:
			if self._closed:
				raise RuntimeError("Asset library is closed")
			path = (self._store.root / request.path).resolve(strict=True)
			if not path.is_relative_to(self._store.root) or not path.is_file():
				raise ValueError("Import source must be a workspace file")
			identifier = uuid4().hex
			target = self._store.files / f"{identifier}{path.suffix.lower()}"
			try:
				digest, size = await self._copy(path, target)
				media = (
					await self._processing.probe(str(target)) if request.kind in ("image", "video", "audio") else None
				)
				if media is not None and not (media.has_audio if request.kind == "audio" else media.has_video):
					raise ValueError("Asset kind does not match its media streams")
				record = AssetRecord(
					id=identifier,
					revision=1,
					name=request.name,
					kind=request.kind,
					path=str(target),
					sha256=digest,
					size=size,
					tags=request.tags,
					provenance=request.provenance,
					license=request.license,
					media=media,
				)
				return self._store.write(record, 0)
			except (OSError, RuntimeError, ValueError, sqlite3.Error, asyncio.CancelledError):
				target.unlink(missing_ok=True)
				raise

	def read(self, asset_id):
		return self._store.read(asset_id)

	def search(self, query="", *, kind=None, tag=None):
		return tuple(
			item
			for item in self._store.all()
			if not item.archived
			and (query.casefold() in item.name.casefold() or query in item.tags)
			and (kind is None or item.kind == kind)
			and (tag is None or tag in item.tags)
		)

	def update(self, asset_id, expected_revision, changes):
		if self._closed:
			raise RuntimeError("Asset library is closed")
		if not changes or not set(changes) <= {"name", "tags", "license", "archived"}:
			raise ValueError("Only name, tags, license and archive state are editable")
		record = self.read(asset_id)
		updated = AssetRecord.model_validate({**record.model_dump(), **changes, "revision": expected_revision + 1})
		return self._store.write(updated, expected_revision)

	def pin(self, owner, asset_ids):
		self._store.pin(owner, asset_ids)

	def usage(self):
		used = sum(item.size for item in self._store.all())
		return {"used_bytes": used, "quota_bytes": self._store.quota, "remaining_bytes": self._store.quota - used}

	async def close(self):
		self._closed = True
		async with self._gate:
			pass

	async def _copy(self, source, target):
		digest, size = hashlib.sha256(), 0
		with source.open("rb") as reader, target.open("xb") as writer:
			while chunk := reader.read(1024 * 1024):
				if self._closed:
					raise RuntimeError("Asset library is closed")
				writer.write(chunk)
				digest.update(chunk)
				size += len(chunk)
				await asyncio.sleep(0)
			if self._closed:
				raise RuntimeError("Asset library is closed")
			writer.flush()
			os.fsync(writer.fileno())
		return digest.hexdigest(), size

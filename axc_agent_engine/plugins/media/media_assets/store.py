"""Host-owned asset metadata and retention database. 宿主持有的素材元数据和引用数据库。"""

import sqlite3
from pathlib import Path

from axc_agent_engine.extensions.errors import NotFoundError, StateConflictError

from .contracts import AssetRecord


class SQLiteAssetStore:
	def __init__(self, path: Path, root: Path, *, quota_bytes: int):
		if type(quota_bytes) is not int or quota_bytes <= 0:
			raise ValueError("Asset quota must be a positive byte count")
		self.root = root.resolve(strict=True)
		self.quota = quota_bytes
		self.files = self.root / "assets"
		self.files.mkdir(exist_ok=True)
		if not self.files.resolve().is_relative_to(self.root):
			raise ValueError("Asset directory must remain within the workspace")
		self._db = sqlite3.connect(path, timeout=1)
		self._db.executescript(
			"CREATE TABLE IF NOT EXISTS media_assets (id TEXT PRIMARY KEY, body TEXT NOT NULL);"
			"CREATE TABLE IF NOT EXISTS media_asset_pins (owner TEXT, asset TEXT, PRIMARY KEY(owner, asset));"
		)

	def read(self, asset_id):
		row = self._db.execute("SELECT body FROM media_assets WHERE id=?", (asset_id,)).fetchone()
		if row is None:
			raise NotFoundError(f"Unknown asset: {asset_id}")
		return AssetRecord.model_validate_json(row[0])

	def all(self):
		return tuple(
			AssetRecord.model_validate_json(row[0])
			for row in self._db.execute("SELECT body FROM media_assets ORDER BY id")
		)

	def write(self, record, expected_revision):
		with self._db:
			self._db.execute("BEGIN IMMEDIATE")
			if expected_revision == 0:
				if sum(item.size for item in self.all()) + record.size > self.quota:
					raise StateConflictError("Asset storage quota exceeded")
				self._db.execute("INSERT INTO media_assets VALUES (?, ?)", (record.id, record.model_dump_json()))
			else:
				if self.read(record.id).revision != expected_revision:
					raise StateConflictError("Asset revision changed")
				self._db.execute("UPDATE media_assets SET body=? WHERE id=?", (record.model_dump_json(), record.id))
		return record

	def pin(self, owner, asset_ids):
		if not owner:
			raise ValueError("A retention owner is required")
		with self._db:
			for identifier in asset_ids:
				self.read(identifier)
				self._db.execute("INSERT OR IGNORE INTO media_asset_pins VALUES (?, ?)", (owner, identifier))

	def release(self, owner):
		with self._db:
			self._db.execute("DELETE FROM media_asset_pins WHERE owner=?", (owner,))

	def purge(self, asset_id):
		record = self.read(asset_id)
		if (
			not record.archived
			or self._db.execute("SELECT 1 FROM media_asset_pins WHERE asset=?", (asset_id,)).fetchone()
		):
			raise StateConflictError("Only archived, unreferenced assets may be purged by the host")
		path = Path(record.path)
		if not path.is_relative_to(self.files):
			raise ValueError("Asset is not owned by this library")
		trash = path.with_name(f".purge-{path.name}")
		if trash.exists():
			raise StateConflictError("An interrupted purge requires host reconciliation")
		path.rename(trash)
		try:
			with self._db:
				self._db.execute("DELETE FROM media_assets WHERE id=?", (asset_id,))
		except sqlite3.Error:
			trash.rename(path)
			raise
		trash.unlink()

	def close(self):
		self._db.close()

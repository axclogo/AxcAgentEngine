"""Durable business progress, separate from task scheduling. 持久业务进度，与任务调度分离。"""

import sqlite3
from pathlib import Path

from axc_agent_engine.extensions.errors import NotFoundError, StateConflictError

from .contracts import ProductionRecord


class SQLiteProductionStore:
	def __init__(self, path: Path):
		self._db = sqlite3.connect(path, timeout=1)
		self._db.execute(
			"CREATE TABLE IF NOT EXISTS video_productions "
			"(id TEXT PRIMARY KEY, revision INTEGER NOT NULL, output TEXT UNIQUE NOT NULL, body TEXT NOT NULL)"
		)
		self._db.commit()

	def read(self, identifier: str) -> ProductionRecord:
		row = self._db.execute("SELECT body FROM video_productions WHERE id=?", (identifier,)).fetchone()
		if row is None:
			raise NotFoundError(f"Production not found: {identifier}")
		return ProductionRecord.model_validate_json(row[0])

	def create(self, record: ProductionRecord) -> ProductionRecord:
		with self._db:
			self._db.execute(
				"INSERT INTO video_productions VALUES (?, ?, ?, ?)",
				(record.id, record.revision, record.spec.output, record.model_dump_json(round_trip=True)),
			)
		return record

	def update(self, record: ProductionRecord, expected_revision: int) -> ProductionRecord:
		with self._db:
			cursor = self._db.execute(
				"UPDATE video_productions SET revision=?, body=? WHERE id=? AND revision=?",
				(record.revision, record.model_dump_json(round_trip=True), record.id, expected_revision),
			)
			if cursor.rowcount != 1:
				raise StateConflictError(f"Production changed concurrently: {record.id}")
		return record

	def close(self) -> None:
		self._db.close()

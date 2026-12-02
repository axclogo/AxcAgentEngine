"""Atomic job reservations and compare-and-swap updates. 原子作业预算预留与版本更新。"""

import sqlite3
from pathlib import Path

from axc_agent_engine.extensions.errors import NotFoundError, StateConflictError

from .contracts import GenerationBatch, GenerationJob


class SQLiteJobStore:
	def __init__(self, path: Path):
		self._db = sqlite3.connect(path, timeout=1)
		self._db.execute(
			"CREATE TABLE IF NOT EXISTS media_jobs "
			"(id TEXT PRIMARY KEY, revision INTEGER NOT NULL, reserved INTEGER NOT NULL, body TEXT NOT NULL)"
		)
		self._db.commit()
		self._db.execute("CREATE TABLE IF NOT EXISTS media_batches (id TEXT PRIMARY KEY, body TEXT NOT NULL)")
		self._db.commit()

	def bind_currency(self, currency: str) -> None:
		with self._db:
			self._db.execute("CREATE TABLE IF NOT EXISTS media_budget (id INTEGER PRIMARY KEY, currency TEXT NOT NULL)")
			self._db.execute("INSERT OR IGNORE INTO media_budget VALUES (1, ?)", (currency,))
			stored = self._db.execute("SELECT currency FROM media_budget WHERE id=1").fetchone()[0]
			if stored != currency:
				raise ValueError("A generation ledger cannot change currency")

	def read(self, job_id: str) -> GenerationJob:
		row = self._db.execute("SELECT body FROM media_jobs WHERE id=?", (job_id,)).fetchone()
		if row is None:
			raise NotFoundError(f"Generation job not found: {job_id}")
		return GenerationJob.model_validate_json(row[0])

	def reserve(self, job: GenerationJob, budget: int) -> GenerationJob:
		self.reserve_batch((job,), budget)
		return job

	def reserve_batch(self, jobs: tuple[GenerationJob, ...], budget: int, batch: GenerationBatch | None = None):
		with self._db:
			self._db.execute("BEGIN IMMEDIATE")
			used = self._db.execute("SELECT COALESCE(SUM(reserved), 0) FROM media_jobs").fetchone()[0]
			if used + sum(job.quote.maximum_cost for job in jobs) > budget:
				raise StateConflictError("Generation budget exhausted")
			self._db.executemany(
				"INSERT INTO media_jobs VALUES (?, ?, ?, ?)",
				[(job.id, job.revision, job.quote.maximum_cost, job.model_dump_json()) for job in jobs],
			)
			if batch is not None:
				self._db.execute("INSERT INTO media_batches VALUES (?, ?)", (batch.id, batch.model_dump_json()))

	def read_batch(self, batch_id: str) -> GenerationBatch:
		row = self._db.execute("SELECT body FROM media_batches WHERE id=?", (batch_id,)).fetchone()
		if row is None:
			raise NotFoundError(f"Generation batch not found: {batch_id}")
		return GenerationBatch.model_validate_json(row[0])

	def update(self, job: GenerationJob, expected_revision: int) -> GenerationJob:
		reserved = max(job.quote.maximum_cost, job.result.charged_cost if job.result is not None else 0)
		if job.status in ("succeeded", "failed", "cancelled"):
			reserved = job.result.charged_cost if job.result is not None else 0
		with self._db:
			cursor = self._db.execute(
				"UPDATE media_jobs SET revision=?, reserved=?, body=? WHERE id=? AND revision=?",
				(job.revision, reserved, job.model_dump_json(), job.id, expected_revision),
			)
			if cursor.rowcount != 1:
				raise StateConflictError(f"Generation job changed concurrently: {job.id}")
		return job

	def close(self) -> None:
		self._db.close()

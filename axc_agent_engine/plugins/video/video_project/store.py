"""Append-only SQLite project revisions with optimistic concurrency. 带乐观并发的 SQLite 追加项目版本。"""

import sqlite3
from pathlib import Path

from axc_agent_engine.extensions.errors import NotFoundError, StateConflictError

from .contracts import Project, Revision


class SQLiteProjectStore:
	def __init__(self, path: Path):
		self._db = sqlite3.connect(path, timeout=1)
		self._db.execute(
			"CREATE TABLE IF NOT EXISTS video_projects "
			"(id TEXT NOT NULL, revision INTEGER NOT NULL, body TEXT NOT NULL, PRIMARY KEY(id, revision))"
		)
		self._db.commit()

	def read(self, project_id: str, revision: int | None = None) -> Revision:
		query = "SELECT revision, body FROM video_projects WHERE id=?"
		args = (project_id,) if revision is None else (project_id, revision)
		query += " ORDER BY revision DESC LIMIT 1" if revision is None else " AND revision=?"
		row = self._db.execute(query, args).fetchone()
		if row is None:
			raise NotFoundError(f"Project revision not found: {project_id}/{revision}")
		return Revision(number=row[0], project=Project.model_validate_json(row[1]))

	def save(self, project: Project, expected_revision: int) -> Revision:
		if type(expected_revision) is not int or expected_revision < 0:
			raise ValueError("expected_revision must be a nonnegative integer; zero creates a project")
		project = Project.model_validate(project.model_dump())
		with self._db:
			self._db.execute("BEGIN IMMEDIATE")
			row = self._db.execute("SELECT MAX(revision) FROM video_projects WHERE id=?", (project.id,)).fetchone()
			current = row[0] or 0
			if current != expected_revision:
				raise StateConflictError(f"Project {project.id}: expected {expected_revision}, found {current}")
			number = current + 1
			self._db.execute(
				"INSERT INTO video_projects VALUES (?, ?, ?)", (project.id, number, project.model_dump_json())
			)
		return Revision(number=number, project=project)

	def history(self, project_id: str) -> tuple[int, ...]:
		self.read(project_id)
		rows = self._db.execute("SELECT revision FROM video_projects WHERE id=? ORDER BY revision", (project_id,))
		return tuple(row[0] for row in rows)

	def restore(self, project_id: str, revision: int, expected_revision: int) -> Revision:
		return self.save(self.read(project_id, revision).project, expected_revision)

	def close(self) -> None:
		self._db.close()

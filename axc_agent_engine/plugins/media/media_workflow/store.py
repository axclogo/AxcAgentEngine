"""Append-only recipe versions and compare-and-swap runs. 追加配方版本与乐观锁执行记录。"""

import sqlite3
from pathlib import Path

from axc_agent_engine.extensions.errors import NotFoundError, StateConflictError

from .contracts import MediaRecipe, RecipeRevision, RecipeRun


class SQLiteRecipeStore:
	def __init__(self, path: Path):
		self._db = sqlite3.connect(path, timeout=1)
		self._db.executescript(
			"CREATE TABLE IF NOT EXISTS media_recipes "
			"(id TEXT, revision INTEGER, body TEXT, PRIMARY KEY(id,revision));"
			"CREATE TABLE IF NOT EXISTS media_recipe_runs (id TEXT PRIMARY KEY, revision INTEGER, body TEXT);"
		)

	def read_recipe(self, recipe_id, revision=None):
		query = "SELECT revision,body FROM media_recipes WHERE id=?"
		query += " ORDER BY revision DESC LIMIT 1" if revision is None else " AND revision=?"
		row = self._db.execute(query, (recipe_id,) if revision is None else (recipe_id, revision)).fetchone()
		if row is None:
			raise NotFoundError("Unknown media recipe revision")
		return RecipeRevision(number=row[0], recipe=MediaRecipe.model_validate_json(row[1]))

	def save_recipe(self, recipe, expected_revision):
		if type(expected_revision) is not int or expected_revision < 0:
			raise ValueError("Expected recipe revision must be a nonnegative integer")
		recipe = MediaRecipe.model_validate(recipe.model_dump())
		with self._db:
			self._db.execute("BEGIN IMMEDIATE")
			current = (
				self._db.execute("SELECT MAX(revision) FROM media_recipes WHERE id=?", (recipe.id,)).fetchone()[0] or 0
			)
			if current != expected_revision:
				raise StateConflictError("Recipe revision changed")
			self._db.execute(
				"INSERT INTO media_recipes VALUES (?, ?, ?)", (recipe.id, current + 1, recipe.model_dump_json())
			)
		return RecipeRevision(number=current + 1, recipe=recipe)

	def read(self, run_id):
		row = self._db.execute("SELECT body FROM media_recipe_runs WHERE id=?", (run_id,)).fetchone()
		if row is None:
			raise NotFoundError("Unknown media recipe run")
		return RecipeRun.model_validate_json(row[0])

	def write(self, record, expected_revision):
		with self._db:
			if expected_revision == 0:
				self._db.execute(
					"INSERT INTO media_recipe_runs VALUES (?, ?, ?)",
					(record.id, record.revision, record.model_dump_json()),
				)
			else:
				cursor = self._db.execute(
					"UPDATE media_recipe_runs SET revision=?,body=? WHERE id=? AND revision=?",
					(record.revision, record.model_dump_json(), record.id, expected_revision),
				)
				if cursor.rowcount != 1:
					raise StateConflictError("Recipe run changed concurrently")
		return record

	def close(self):
		self._db.close()

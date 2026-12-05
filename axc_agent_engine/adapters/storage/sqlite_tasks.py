"""SQLite task transactions run off the event loop. SQLite 任务事务在事件循环外运行。"""

import asyncio
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import TypeVar

from axc_agent_engine.extensions.errors import HostActionRequiredError, InvalidArgumentError
from axc_agent_engine.plugins.runtime.task_runtime.domain.storage import RecordTransaction
from axc_agent_engine.plugins.runtime.task_runtime.ports import TaskTransaction

T = TypeVar("T")


class _SQLiteTable:
	def __init__(self, connection: sqlite3.Connection, scope_id: str) -> None:
		self._connection = connection
		self._scope_id = scope_id

	def read(self, key: str) -> str | None:
		row = self._connection.execute(
			"SELECT value FROM task_records WHERE scope = ? AND key = ?",
			(self._scope_id, key),
		).fetchone()
		return row[0] if row is not None else None

	def write(self, key: str, value: str) -> None:
		self._connection.execute(
			"INSERT INTO task_records(scope, key, value) VALUES (?, ?, ?) "
			"ON CONFLICT(scope, key) DO UPDATE SET value = excluded.value",
			(self._scope_id, key, value),
		)

	def scan(self, prefix: str, after: str = "") -> list[str]:
		rows = self._connection.execute(
			"SELECT value FROM task_records WHERE scope = ? AND key >= ? AND key < ? AND key > ? ORDER BY key",
			(self._scope_id, prefix, prefix + "\uffff", after),
		)
		return [row[0] for row in rows]

	def select_tasks(self, statuses: tuple[str, ...], after: str, limit: int) -> list[str]:
		placeholders = ",".join("?" for _ in statuses)
		rows = self._connection.execute(
			"SELECT value FROM task_records WHERE scope = ? AND key >= 'task/' AND key < 'task0' "
			f"AND json_extract(value, '$.status') IN ({placeholders}) AND key > ? ORDER BY key LIMIT ?",
			(self._scope_id, *statuses, f"task/{after}", limit),
		)
		return [row[0] for row in rows]


class SQLiteTaskStore:
	"""The host explicitly initializes a persistent database. 宿主显式初始化持久数据库。"""

	def __init__(self, path: str | Path) -> None:
		if not str(path).strip() or str(path) == ":memory:":
			raise InvalidArgumentError("SQLiteTaskStore requires a persistent file path")
		try:
			self.path = Path(path).resolve()
		except OSError as exc:
			raise InvalidArgumentError(f"Cannot resolve task database path: {path}") from exc

	async def initialize(self) -> None:
		await self._run(self._initialize)

	def _initialize(self) -> None:
		try:
			with closing(sqlite3.connect(self.path)) as connection, connection:
				connection.execute("PRAGMA journal_mode = WAL")
				connection.execute(
					"CREATE TABLE IF NOT EXISTS task_records ("
					"scope TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY(scope, key))",
				)
				connection.execute(
					"CREATE INDEX IF NOT EXISTS task_status ON task_records "
					"(scope, json_extract(value, '$.status'), key) WHERE key >= 'task/' AND key < 'task0'"
				)
		except sqlite3.Error as exc:
			raise HostActionRequiredError(f"Cannot initialize task database {self.path}: {exc}") from exc

	async def transact(self, scope_id: str, operation: Callable[[TaskTransaction], T]) -> T:
		return await self._run(self._transact, scope_id, operation)

	async def read(self, scope_id: str, operation: Callable[[TaskTransaction], T]) -> T:
		return await self._run(self._transact, scope_id, operation, True)

	async def _run(self, operation: Callable[..., T], *args) -> T:
		"""Join the owned thread before acknowledging cancellation. 确认取消前等待自有线程完成，保留存储错误。"""
		pending = asyncio.create_task(asyncio.to_thread(operation, *args))
		cancelled = None
		while not pending.done():
			try:
				await asyncio.shield(pending)
			except asyncio.CancelledError as exc:
				cancelled = exc
		result = pending.result()
		if cancelled is not None:
			raise cancelled
		return result

	def _transact(self, scope_id: str, operation: Callable[[TaskTransaction], T], readonly: bool = False) -> T:
		try:
			with (
				closing(sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=5.0)) as connection,
				connection,
			):
				if readonly:
					connection.execute("PRAGMA query_only = ON")
				connection.execute("BEGIN" if readonly else "BEGIN IMMEDIATE")
				transaction = RecordTransaction(_SQLiteTable(connection, scope_id), scope_id, time.time())
				return operation(transaction)
		except sqlite3.Error as exc:
			raise HostActionRequiredError(f"Cannot access task database {self.path}: {exc}") from exc

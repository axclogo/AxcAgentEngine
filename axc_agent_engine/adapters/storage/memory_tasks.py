"""Explicit in-memory task backend with atomic rollback. 显式内存任务后端，支持原子回滚。"""

import asyncio
import json
import time
from collections.abc import Callable
from typing import TypeVar

from axc_agent_engine.plugins.runtime.task_runtime.domain.storage import RecordTransaction
from axc_agent_engine.plugins.runtime.task_runtime.ports import TaskTransaction

T = TypeVar("T")


class _MemoryTable:
	def __init__(self, records: dict[str, str], readonly: bool = False) -> None:
		self.records = records
		self.readonly = readonly

	def read(self, key: str) -> str | None:
		return self.records.get(key)

	def write(self, key: str, value: str) -> None:
		if self.readonly:
			raise RuntimeError("Cannot mutate a read-only task transaction")
		self.records[key] = value

	def scan(self, prefix: str, after: str = "") -> list[str]:
		return [value for key, value in sorted(self.records.items()) if key.startswith(prefix) and key > after]

	def select_tasks(self, statuses: tuple[str, ...], after: str, limit: int) -> list[str]:
		results = []
		for key, value in sorted(self.records.items()):
			if key.startswith("task/") and key > f"task/{after}" and json.loads(value)["status"] in statuses:
				results.append(value)
				if len(results) == limit:
					break
		return results


class InMemoryTaskStore:
	def __init__(self, clock: Callable[[], float] = time.time) -> None:
		self._scopes: dict[str, dict[str, str]] = {}
		self._lock = asyncio.Lock()
		self._clock = clock

	async def transact(self, scope_id: str, operation: Callable[[TaskTransaction], T]) -> T:
		async with self._lock:
			records = dict(self._scopes.get(scope_id, {}))
			result = operation(RecordTransaction(_MemoryTable(records), scope_id, self._clock()))
			self._scopes[scope_id] = records
			return result

	async def read(self, scope_id: str, operation: Callable[[TaskTransaction], T]) -> T:
		async with self._lock:
			table = _MemoryTable(self._scopes.get(scope_id, {}), readonly=True)
			return operation(RecordTransaction(table, scope_id, self._clock()))

"""Public data contracts and reference implementations. 公共数据契约与参考实现。"""

from __future__ import annotations

import asyncio
import builtins
from collections import OrderedDict
from copy import deepcopy

from axc_agent_engine.extensions.checkpoint import Checkpoint


class InMemoryCheckpointStore:
	"""Bounded in-memory checkpoint store for local development and tests. 供本地开发和测试使用的有界内存检查点存储。"""

	def __init__(self, max_runs: int = 1000, max_checkpoints_per_run: int = 1000) -> None:
		self._runs: OrderedDict[str, list[Checkpoint]] = OrderedDict()
		self._max_runs = max_runs
		self._max_checkpoints_per_run = max_checkpoints_per_run
		self._lock = asyncio.Lock()

	async def save(self, checkpoint: Checkpoint) -> None:
		if not checkpoint.run_id:
			raise ValueError("checkpoint.run_id is required")
		async with self._lock:
			items = self._runs.setdefault(checkpoint.run_id, [])
			items.append(deepcopy(checkpoint))
			items.sort(key=lambda item: item.sequence)
			if self._max_checkpoints_per_run > 0 and len(items) > self._max_checkpoints_per_run:
				del items[: len(items) - self._max_checkpoints_per_run]
			self._runs.move_to_end(checkpoint.run_id)
			while self._max_runs > 0 and len(self._runs) > self._max_runs:
				self._runs.popitem(last=False)

	async def latest(self, run_id: str) -> Checkpoint | None:
		async with self._lock:
			items = self._runs.get(run_id)
			if not items:
				return None
			self._runs.move_to_end(run_id)
			return deepcopy(items[-1])

	async def list(self, run_id: str) -> list[Checkpoint]:
		async with self._lock:
			items = self._runs.get(run_id, [])
			if items:
				self._runs.move_to_end(run_id)
			return deepcopy(items)

	async def list_runs(self, status: str | None = None, kind: str | None = None) -> builtins.list[str]:
		async with self._lock:
			matches: list[str] = []
			for run_id, items in self._runs.items():
				latest = items[-1]
				if status is not None and str(latest.status) != str(status):
					continue
				if kind is not None and latest.kind != kind:
					continue
				matches.append(run_id)
			return matches

	async def delete_run(self, run_id: str) -> None:
		async with self._lock:
			self._runs.pop(run_id, None)

	def stats(self) -> dict[str, int]:
		return {
			"runs": len(self._runs),
			"checkpoints": sum(len(items) for items in self._runs.values()),
			"max_runs": self._max_runs,
			"max_checkpoints_per_run": self._max_checkpoints_per_run,
		}

"""Public data contracts and reference implementations. 公共数据契约与参考实现。"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from copy import deepcopy

from axc_agent_engine.extensions.checkpoint import Checkpoint, CheckpointStatus, CheckpointStoreStats
from axc_agent_engine.extensions.errors import InvalidArgumentError, NotFoundError


class InMemoryCheckpointStore:
	"""Bounded in-memory checkpoint store for local development and tests. 供本地开发和测试使用的有界内存检查点存储。"""

	def __init__(self, max_runs: int | None = 1000, max_checkpoints_per_run: int | None = 1000) -> None:
		for name, value in (("max_runs", max_runs), ("max_checkpoints_per_run", max_checkpoints_per_run)):
			if value is not None and (type(value) is not int or value < 1):
				raise InvalidArgumentError(f"CheckpointStore {name} must be a positive integer or None")
		self._runs: OrderedDict[str, list[Checkpoint]] = OrderedDict()
		self._max_runs = max_runs
		self._max_checkpoints_per_run = max_checkpoints_per_run
		self._lock = asyncio.Lock()

	async def save_checkpoint(self, checkpoint: Checkpoint) -> None:
		"""Save a detached snapshot and enforce retention limits. 保存独立快照，并按容量规则保留记录。"""
		async with self._lock:
			items = self._runs.setdefault(checkpoint.run_id, [])
			items.append(deepcopy(checkpoint))
			items.sort(key=lambda item: item.sequence)
			if self._max_checkpoints_per_run is not None and len(items) > self._max_checkpoints_per_run:
				del items[: len(items) - self._max_checkpoints_per_run]
			self._runs.move_to_end(checkpoint.run_id)
			while self._max_runs is not None and len(self._runs) > self._max_runs:
				self._runs.popitem(last=False)

	async def find_latest_checkpoint(self, run_id: str) -> Checkpoint | None:
		"""Return a detached latest snapshot or None, refreshing LRU order. 返回最新副本或 None，并更新最近访问顺序。"""
		_require_run_id(run_id)
		async with self._lock:
			items = self._runs.get(run_id)
			if not items:
				return None
			self._runs.move_to_end(run_id)
			return deepcopy(items[-1])

	async def get_latest_checkpoint(self, run_id: str) -> Checkpoint:
		"""Return the latest snapshot; missing runs raise NotFoundError. 返回最新快照；不存在抛 NotFoundError。"""
		checkpoint = await self.find_latest_checkpoint(run_id)
		if checkpoint is None:
			raise NotFoundError(f"Checkpoint run not found: {run_id}")
		return checkpoint

	async def list_checkpoints(self, run_id: str) -> list[Checkpoint]:
		"""Return ordered detached snapshots, or an empty list for absent runs. 返回有序独立副本；不存在返回空列表。"""
		_require_run_id(run_id)
		async with self._lock:
			items = self._runs.get(run_id, [])
			if items:
				self._runs.move_to_end(run_id)
			return deepcopy(items)

	async def list_runs(self, *, status: CheckpointStatus | None = None, kind: str | None = None) -> list[str]:
		"""Read matching run IDs; invalid status raises InvalidArgumentError. 只读匹配运行标识；非法状态抛参数异常。"""
		if status is not None and not isinstance(status, CheckpointStatus):
			raise InvalidArgumentError("CheckpointStore status must be CheckpointStatus or None")
		if kind is not None and (not isinstance(kind, str) or not kind.strip()):
			raise InvalidArgumentError("CheckpointStore kind must be a nonempty string or None")
		async with self._lock:
			matches: list[str] = []
			for run_id, items in self._runs.items():
				latest = items[-1]
				if status is not None and latest.status != status:
					continue
				if kind is not None and latest.kind != kind:
					continue
				matches.append(run_id)
			return matches

	async def delete_run(self, run_id: str) -> None:
		"""Delete all checkpoints for a run; an absent run is already cleared. 删除运行的全部快照；不存在即已清理。"""
		_require_run_id(run_id)
		async with self._lock:
			self._runs.pop(run_id, None)

	def get_stats(self) -> CheckpointStoreStats:
		"""Read current retention counts and limits without mutation. 只读当前保留数量和容量限制。"""
		return CheckpointStoreStats(
			runs=len(self._runs),
			checkpoints=sum(len(items) for items in self._runs.values()),
			max_runs=self._max_runs,
			max_checkpoints_per_run=self._max_checkpoints_per_run,
		)


def _require_run_id(run_id: str) -> None:
	if not isinstance(run_id, str) or not run_id.strip():
		raise InvalidArgumentError(f"Checkpoint run_id must be a nonempty string: {run_id!r}")

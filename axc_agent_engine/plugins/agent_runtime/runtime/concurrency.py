"""Concurrency primitives for engine-level backpressure.

These utilities protect the Agent runtime itself. Transport-level policies such
as per-WebSocket limits still belong to the host.
引擎背压使用的并发控制接口。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from axc_agent_engine.plugin_support.concurrency import ExecutionLimiter


class SessionExecutionGate:
	"""Per-session execution gate.

		By default each session runs one turn at a time. Different session IDs do not
		block each other. Empty session IDs are treated as stateless and bypassed.

	按会话控制执行互斥。"""

	def __init__(self, max_per_session: int = 1, queue_timeout: float = 0.0) -> None:
		self._max_per_session = max(0, int(max_per_session or 0))
		self._queue_timeout = float(queue_timeout or 0.0)
		self._guard = asyncio.Lock()
		self._entries: dict[str, _SessionGateEntry] = {}

	@asynccontextmanager
	async def slot(self, session_id: str) -> AsyncIterator[None]:
		if not session_id:
			yield
			return
		entry = await self._get_entry(session_id)
		try:
			async with entry.limiter.slot():
				yield
		finally:
			await self._release_entry(session_id)

	@asynccontextmanager
	async def reset(self, session_id: str) -> AsyncIterator[None]:
		"""Exclude named runs during reset and reject an occupied scope. 重置期间阻止新会话写入，占用时明确报错。"""
		async with self._guard:
			if session_id in self._entries or (not session_id and self._entries):
				raise RuntimeError("Cannot reset a session with active or queued runs")
			yield

	@asynccontextmanager
	async def exclusive(self, session_id: str) -> AsyncIterator[None]:
		"""Reject busy sessions without queueing; exclude new runs. 拒绝忙碌会话且不排队，阻止新运行。"""
		if not session_id:
			raise ValueError("session_id must be nonempty")
		if self._guard.locked() or session_id in self._entries:
			raise RuntimeError("Session is busy; exclusive host operation cannot start")
		async with self._guard:
			entry = _SessionGateEntry(ExecutionLimiter(1, name="exclusive session operation", suspendable=False))
			entry.ref_count = 1
			self._entries[session_id] = entry
		try:
			async with entry.limiter.slot():
				yield
		finally:
			await self._release_entry(session_id)

	async def _get_entry(self, session_id: str) -> _SessionGateEntry:
		async with self._guard:
			entry = self._entries.get(session_id)
			if entry is None:
				entry = _SessionGateEntry(
					ExecutionLimiter(self._max_per_session, self._queue_timeout, f"session '{session_id}'", False)
				)
				self._entries[session_id] = entry
			entry.ref_count += 1
			return entry

	async def _release_entry(self, session_id: str) -> None:
		async with self._guard:
			entry = self._entries.get(session_id)
			if not entry:
				return
			entry.ref_count -= 1
			if entry.ref_count <= 0:
				self._entries.pop(session_id, None)


class _SessionGateEntry:
	__slots__ = ("limiter", "ref_count")

	def __init__(self, limiter: ExecutionLimiter) -> None:
		self.limiter = limiter
		self.ref_count = 0

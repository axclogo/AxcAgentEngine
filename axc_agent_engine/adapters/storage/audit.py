"""Public data contracts and reference implementations. 公共数据契约与参考实现。"""

from __future__ import annotations

import asyncio
from collections import deque

from axc_agent_engine.extensions.audit import AuditEvent


class InMemoryAuditSink:
	"""Bounded in-memory audit sink for tests and local development. 用于测试和本地开发的有界内存审计存储。"""

	def __init__(self, max_events: int = 10000) -> None:
		self._events: deque[AuditEvent] = deque(maxlen=max_events)
		self._lock = asyncio.Lock()

	async def record(self, event: AuditEvent) -> None:
		async with self._lock:
			self._events.append(event)

	async def list_events(self, event_type: str = "") -> list[AuditEvent]:
		async with self._lock:
			if not event_type:
				return list(self._events)
			return [event for event in self._events if event.type == event_type]

	def count(self) -> int:
		return len(self._events)

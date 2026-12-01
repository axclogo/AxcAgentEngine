"""Concurrency primitives for engine-level backpressure.

These utilities protect the Agent runtime itself. Transport-level policies such
as per-WebSocket limits still belong to the host.
引擎背压使用的并发控制接口。"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from axc_agent_engine.extensions.errors import ExecutionTimeoutError
from axc_agent_engine.plugin_support.execution_slots import ExecutionPermit, current_permit_scope


class ExecutionLimiter:
	"""Async semaphore wrapper with optional acquire timeout. 支持等待超时的异步信号量。"""

	def __init__(
		self, limit: int = 0, queue_timeout: float = 0.0, name: str = "execution", suspendable: bool = True
	) -> None:
		self._limit = int(limit or 0)
		self._queue_timeout = float(queue_timeout or 0.0)
		self._name = name
		self._suspendable = suspendable
		self._semaphore = asyncio.Semaphore(self._limit) if self._limit > 0 else None

	@asynccontextmanager
	async def slot(self) -> AsyncIterator[None]:
		if self._semaphore is None:
			yield
			return
		try:
			if self._queue_timeout > 0:
				await asyncio.wait_for(self._semaphore.acquire(), timeout=self._queue_timeout)
			else:
				await self._semaphore.acquire()
		except TimeoutError as e:
			raise ExecutionTimeoutError(f"{self._name} concurrency queue timeout after {self._queue_timeout}s") from e
		permit = ExecutionPermit(self._semaphore)
		scope = current_permit_scope() if self._suspendable else None
		if scope is not None:
			scope.permits.append(permit)
		try:
			yield
		finally:
			permit.release()
			if scope is not None:
				scope.permits.remove(permit)

	@property
	def limit(self) -> int:
		return self._limit


class RateLimiter:
	"""Combined concurrency and fixed-window request limiter. 组合并发数和固定窗口请求数限制。"""

	def __init__(self, max_concurrent: int = 0, requests_per_minute: int = 0, queue_timeout: float = 0.0) -> None:
		self._concurrency = ExecutionLimiter(max_concurrent, queue_timeout, name="provider")
		self._rpm = int(requests_per_minute or 0)
		self._queue_timeout = float(queue_timeout or 0.0)
		self._lock = asyncio.Lock()
		self._timestamps: deque[float] = deque()

	@asynccontextmanager
	async def slot(self) -> AsyncIterator[None]:
		await self._acquire_rpm()
		async with self._concurrency.slot():
			yield

	async def _acquire_rpm(self) -> None:
		if self._rpm <= 0:
			return
		deadline = time.monotonic() + self._queue_timeout if self._queue_timeout > 0 else 0.0
		while True:
			async with self._lock:
				now = time.monotonic()
				while self._timestamps and now - self._timestamps[0] >= 60.0:
					self._timestamps.popleft()
				if len(self._timestamps) < self._rpm:
					self._timestamps.append(now)
					return
				sleep_for = max(0.0, 60.0 - (now - self._timestamps[0]))
			if deadline and time.monotonic() + sleep_for > deadline:
				raise ExecutionTimeoutError(f"provider rate limit queue timeout after {self._queue_timeout}s")
			await asyncio.sleep(sleep_for)

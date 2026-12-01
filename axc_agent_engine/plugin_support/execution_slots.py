"""Scoped, suspendable execution capacity. 具有作用域且可暂停的执行容量。"""

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass(eq=False)
class ExecutionPermit:
	semaphore: asyncio.Semaphore
	held: bool = True

	def release(self) -> None:
		if self.held:
			self.held = False
			self.semaphore.release()

	async def acquire(self) -> None:
		if not self.held:
			await self.semaphore.acquire()
			self.held = True


@dataclass
class PermitScope:
	permits: list[ExecutionPermit] = field(default_factory=list)
	waiters: int = 0
	guard: asyncio.Lock = field(default_factory=asyncio.Lock)


_scope: ContextVar[PermitScope | None] = ContextVar("execution_permit_scope", default=None)


def current_permit_scope() -> PermitScope | None:
	return _scope.get()


@contextmanager
def permit_scope() -> Iterator[None]:
	token = _scope.set(PermitScope())
	try:
		yield
	finally:
		_scope.reset(token)


@asynccontextmanager
async def suspend_execution_slots() -> AsyncIterator[None]:
	scope = _scope.get()
	if scope is None:
		yield
		return
	async with scope.guard:
		scope.waiters += 1
		if scope.waiters == 1:
			for permit in reversed(scope.permits):
				permit.release()
	resuming = False
	try:
		yield
		resuming = True
	finally:
		async with scope.guard:
			scope.waiters -= 1
			if scope.waiters == 0 and resuming:
				for permit in scope.permits:
					await permit.acquire()

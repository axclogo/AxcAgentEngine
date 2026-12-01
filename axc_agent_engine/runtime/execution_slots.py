"""Release execution capacity while a task waits on children. 任务等待子任务时释放执行配额。"""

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
class ExecutionScope:
	task_id: str
	permits: list[ExecutionPermit] = field(default_factory=list)
	waiters: int = 0
	guard: asyncio.Lock = field(default_factory=asyncio.Lock)


_scope: ContextVar[ExecutionScope | None] = ContextVar("task_execution_scope", default=None)


def execution_scope() -> ExecutionScope | None:
	return _scope.get()


@contextmanager
def task_execution_scope(task_id: str) -> Iterator[None]:
	token = _scope.set(ExecutionScope(task_id))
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

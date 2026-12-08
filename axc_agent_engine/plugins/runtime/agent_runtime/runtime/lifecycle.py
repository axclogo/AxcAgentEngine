"""Own demand-driven run producers independently of their consumers. 独立于消费者管理按需推进的运行生产者。"""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing
from typing import TypeVar

from axc_agent_engine.extensions.errors import StateConflictError
from axc_agent_engine.extensions.events import TERMINAL_EVENTS, Event

T = TypeVar("T")


async def finish_cleanup(operation: Awaitable[None], original: BaseException | None) -> None:
	"""Report cleanup failures without replacing the original cause. 清理错误不覆盖原始原因。"""
	result = (await asyncio.gather(operation, return_exceptions=True))[0]
	if not isinstance(result, BaseException):
		return
	if original is None:
		raise result
	if isinstance(original, Exception):
		raise BaseExceptionGroup("Execution and cleanup failed", [original, result]) from None
	original.add_note(f"Cleanup also failed: {type(result).__name__}: {result}")


class RunStreams:
	"""Stop admission before joining every owned stream. 先停止接收，再等待所有所属流退出。"""

	def __init__(self) -> None:
		self.closed = False
		self._runs: set[_RunStream] = set()
		self._calls: set[asyncio.Task] = set()

	def require_open(self) -> None:
		if self.closed:
			raise StateConflictError("Agent is closed")

	async def stream(self, factory: Callable[[], AsyncGenerator[Event, None]]) -> AsyncGenerator[Event, None]:
		self.require_open()
		run = _RunStream(factory)
		self._runs.add(run)
		run.task.add_done_callback(lambda _: self._runs.discard(run))
		try:
			while True:
				event = await run.next()
				yield event
				if event.type in TERMINAL_EVENTS:
					return
		finally:
			await run.close()

	async def call(self, factory: Callable[[], Awaitable[T]]) -> T:
		self.require_open()
		task = asyncio.ensure_future(factory())
		self._calls.add(task)
		task.add_done_callback(self._calls.discard)
		try:
			return await task
		finally:
			self._calls.discard(task)

	def check_shutdown(self) -> None:
		current = asyncio.current_task()
		if current in self._calls or any(run.task is current for run in self._runs):
			raise StateConflictError("An active run cannot close its own Agent")

	def stop_admission(self) -> None:
		self.check_shutdown()
		self.closed = True

	async def close(self) -> None:
		self.stop_admission()
		calls = tuple(self._calls)
		for task in calls:
			task.cancel()
		results = await asyncio.gather(*(run.close() for run in tuple(self._runs)), *calls, return_exceptions=True)
		errors = [
			error
			for error in results
			if isinstance(error, BaseException) and not isinstance(error, asyncio.CancelledError)
		]
		if errors:
			raise BaseExceptionGroup("Run cleanup failed", errors)


class _RunStream:
	"""Keep generator context and cancellation in one producer task. 将生成器上下文与取消保留在同一生产任务中。"""

	def __init__(self, factory: Callable[[], AsyncGenerator[Event, None]]) -> None:
		self._requests: asyncio.Queue[asyncio.Future[Event]] = asyncio.Queue(maxsize=1)
		self._closing = False
		self._pending: asyncio.Future[Event] | None = None
		self.task = asyncio.create_task(self._drive(factory))
		self.task.add_done_callback(self._finished)

	async def next(self) -> Event:
		if self.task.done():
			if not self.task.cancelled():
				self.task.result()
			return Event.cancelled("Agent closed")
		result: asyncio.Future[Event] = asyncio.get_running_loop().create_future()
		self._requests.put_nowait(result)
		return await result

	async def _drive(self, factory: Callable[[], AsyncGenerator[Event, None]]) -> None:
		try:
			async with aclosing(factory()) as source:
				while not self._closing:
					pending = self._pending = await self._requests.get()
					event = await anext(source)
					if event.type in TERMINAL_EVENTS:
						break
					if not pending.done():
						pending.set_result(event)
					self._pending = None
			if self._pending is not None and not self._pending.done():
				self._pending.set_result(event)
		except asyncio.CancelledError:
			return

	def _finished(self, task: asyncio.Task) -> None:
		error = None if task.cancelled() else task.exception()
		pending = [self._pending] if self._pending is not None else []
		while not self._requests.empty():
			pending.append(self._requests.get_nowait())
		for request in pending:
			if not request.done():
				if error is not None:
					request.set_exception(error)
				else:
					request.set_result(Event.cancelled("Agent closed"))

	async def close(self) -> None:
		if not self._closing:
			self._closing = True
			if not self.task.done():
				self.task.cancel()
		result = (await asyncio.shield(asyncio.gather(self.task, return_exceptions=True)))[0]
		if isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError):
			raise result

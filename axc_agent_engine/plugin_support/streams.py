"""Async task cleanup helpers.
中文：异步任务清理辅助函数。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any, TypeVar


async def cancel_and_wait(task: asyncio.Task[Any] | None) -> None:
	"""Cancel and join a producer, preserving cleanup failures.
	取消并回收生产任务，保留清理异常。"""
	if task is None:
		return
	if not task.done():
		task.cancel()
	await asyncio.gather(task, return_exceptions=True)
	if not task.cancelled():
		task.result()


async def cancel_all_and_wait(tasks: Sequence[asyncio.Task[Any]]) -> None:
	"""Join every sibling and retain all cleanup failures. 等待全部并行任务并保留所有清理失败。"""
	for task in tasks:
		task.cancel()
	try:
		await asyncio.gather(*tasks, return_exceptions=True)
	finally:
		errors = [error for task in tasks if not task.cancelled() and (error := task.exception()) is not None]
		if len(errors) == 1:
			raise errors[0]
		if errors:
			raise BaseExceptionGroup("; ".join(str(error) for error in errors), errors)


Item = TypeVar("Item")


@asynccontextmanager
async def managed_stream(stream: AsyncIterator[Item]) -> AsyncIterator[AsyncIterator[Item]]:
	"""Propagate consumer shutdown to streams that support aclose. 将关闭通知传递给支持关闭的流。"""
	try:
		yield stream
	finally:
		close = getattr(stream, "aclose", None)
		if close is not None:
			await close()


async def stream_until(
	stream: AsyncIterator[Item], deadline: float | None, expired: Item
) -> AsyncGenerator[Item, None]:
	"""Time producer awaits without cancelling the consumer. 只对生产端等待计时，避免取消消费方。"""
	loop = asyncio.get_running_loop()
	async with managed_stream(stream):
		while deadline is None or loop.time() < deadline:
			timer = asyncio.timeout_at(deadline)
			try:
				async with timer:
					try:
						item = await anext(stream)
					except asyncio.CancelledError:
						if not timer.expired():
							raise
						break
			except StopAsyncIteration:
				if timer.expired():
					break
				return
			if timer.expired():
				break
			yield item
	yield expired

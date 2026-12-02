"""Preserve operation and cleanup failures together. 同时保留操作与清理失败。"""

from collections.abc import Awaitable, Callable
from sys import exception


async def cleanup_failed_operation(original: BaseException, cleanup: Callable[[], Awaitable[None]]) -> None:
	try:
		await cleanup()
	finally:
		failure = exception()
		if failure is not None and failure is not original:
			raise BaseExceptionGroup("MCP operation and cleanup failed", [original, failure])

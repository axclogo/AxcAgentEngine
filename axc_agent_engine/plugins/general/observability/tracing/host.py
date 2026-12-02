"""Host span export callback contract. 宿主跨度导出回调契约。"""

from collections.abc import Coroutine
from typing import Any, Protocol


class TraceExporter(Protocol):
	"""Export one span synchronously or asynchronously. 同步或异步导出一条跨度。"""

	def __call__(self, span: dict[str, Any]) -> Coroutine[Any, Any, None] | None: ...


__all__ = ["TraceExporter"]

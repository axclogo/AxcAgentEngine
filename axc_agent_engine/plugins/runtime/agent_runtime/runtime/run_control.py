"""Run cancellation control primitives. 运行取消控制基础组件。"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from axc_agent_engine.extensions.errors import StateConflictError
from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.run_control import RunTokenPort


@dataclass
class RunControlToken:
	"""Tracks one run and propagates cancellation. 跟踪一次运行并传播取消。"""

	run_id: str
	cancelled: bool = False
	reason: str = ""
	cancelled_event: asyncio.Event = field(default_factory=asyncio.Event)
	tasks: set[asyncio.Task] = field(default_factory=set)
	contexts: list[ExecutionContext] = field(default_factory=list)
	children: dict[str, RunTokenPort] = field(default_factory=dict)

	def add_child(self, child: RunTokenPort) -> None:
		self.children[child.run_id] = child

	def remove_child(self, run_id: str) -> None:
		self.children.pop(run_id, None)

	def cancel(self, reason: str = "cancelled") -> None:
		self.cancelled = True
		self.reason = reason or "cancelled"
		self.cancelled_event.set()
		for child in list(self.children.values()):
			child.cancel(self.reason)
		for ctx in list(self.contexts):
			ctx.cancel(self.reason)
		for task in list(self.tasks):
			if not task.done():
				task.cancel()


class RunControlRegistry:
	"""Process-local run cancellation registry. 进程内运行取消注册表。"""

	def __init__(self) -> None:
		self._tokens: dict[str, RunControlToken] = {}
		self._claimed: set[str] = set()
		self._claim_tasks: dict[str, asyncio.Task] = {}
		self._closing = False

	@contextmanager
	def claim(self, run_id: str) -> Iterator[None]:
		"""Reserve an ID before waiting for a slot or reading a checkpoint. 等待执行槽或读取快照前占用运行标识。"""
		if run_id in self._claimed or run_id in self._tokens:
			raise StateConflictError(f"Run ID already active: {run_id}")
		self._claimed.add(run_id)
		task = asyncio.current_task()
		if task is not None:
			self._claim_tasks[run_id] = task
		try:
			if self._closing and task is not None:
				task.cancel("host_closed")
			yield
		finally:
			self._claimed.remove(run_id)
			self._claim_tasks.pop(run_id, None)

	def register(self, run_id: str, ctx: ExecutionContext, task: asyncio.Task | None = None) -> RunControlToken:
		if not run_id:
			raise ValueError("run_id is required")
		token = self._tokens.get(run_id)
		if token is not None and ctx.runtime.agent_owner is not None:
			raise StateConflictError(f"Run ID already active: {run_id}")
		if token is None:
			token = RunControlToken(run_id=run_id)
			self._tokens[run_id] = token
		token.contexts.append(ctx)
		if task:
			token.tasks.add(task)
		if self._closing:
			token.cancel("host_closed")
		elif token.cancelled:
			ctx.cancel(token.reason)
		return token

	def unregister(self, run_id: str, ctx: ExecutionContext, task: asyncio.Task | None = None) -> None:
		token = self._tokens.get(run_id)
		if not token:
			return
		token.contexts = [item for item in token.contexts if item is not ctx]
		if task:
			token.tasks.discard(task)
		if not token.contexts and not token.tasks:
			self._tokens.pop(run_id, None)

	def cancel(self, run_id: str, reason: str = "cancelled") -> bool:
		if not run_id:
			raise ValueError("run_id is required")
		token = self._tokens.get(run_id)
		if token is None:
			return False
		token.cancel(reason)
		return True

	def token(self, run_id: str) -> RunControlToken | None:
		return self._tokens.get(run_id)

	def is_active(self, run_id: str) -> bool:
		return run_id in self._claimed or run_id in self._tokens

	async def close(self) -> None:
		"""Cancel and join every claimed or registered execution before disposal. 释放资源前取消并等待全部已占用或已登记执行。"""
		self._closing = True
		for token in tuple(self._tokens.values()):
			token.cancel("host_closed")
		pending = {task for task in self._claim_tasks.values() if not task.done()}
		for task in pending:
			task.cancel("host_closed")
		tasks = pending | {task for token in self._tokens.values() for task in token.tasks if not task.done()}
		if tasks:
			results = await asyncio.gather(*tasks, return_exceptions=True)
			errors = [
				result
				for result in results
				if isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError)
			]
			if errors:
				raise BaseExceptionGroup("Run cleanup failed", errors)

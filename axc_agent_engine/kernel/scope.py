"""Scoped services, event listeners and cleanup ownership. 作用域服务、事件监听与清理所有权。"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, TypeVar, cast

from axc_agent_engine.kernel.contracts import Cleanup, Handler, ServiceKey

T = TypeVar("T")
_DISPOSING: ContextVar[tuple[object, ...]] = ContextVar("kernel_disposing", default=())


@contextmanager
def disposing(owner: object):
	"""Reject cleanup awaiting its own unfinished operation. 拒绝清理等待自身尚未结束的操作。"""
	token = _DISPOSING.set((*_DISPOSING.get(), owner))
	try:
		yield
	finally:
		_DISPOSING.reset(token)


def reject_reentrant_close(owner: object) -> None:
	if owner in _DISPOSING.get():
		raise RuntimeError("Reentrant close would wait on itself")


async def invoke(function: Callable, *args: object) -> Any:
	"""Await only explicit asynchronous results. 仅等待明确的异步结果。"""
	result = function(*args)
	return await result if inspect.isawaitable(result) else result


class Scope:
	"""Children inherit visibility, never ownership. 子作用域继承可见性而不继承所有权。"""

	def __init__(self, parent: Scope | None = None) -> None:
		self._parent = parent
		self._services: dict[str, tuple[object, Scope]] = {}
		self._listeners: dict[str, list[tuple[Scope, Handler]]] = {}
		self._effects: list[Cleanup] = []
		self._quiesce_effects: list[Cleanup] = []
		self._quiesce_task: asyncio.Task | None = None
		self._quiesce_marker = object()
		self._published: list[tuple[Scope, str]] = []
		self._closed = False
		self._closing = False
		self._close_task: asyncio.Task | None = None
		self._registry = self
		self._declarations: set[str] | None = None
		self._requirements: set[str] | None = (
			None if parent is None or parent._requirements is None else set(parent._requirements)
		)
		self._children: list[tuple[Scope, Cleanup]] = []
		self._retained: dict[str, tuple[object, Scope]] = {}
		self._attach(self.close)

	def require(self, key: ServiceKey[T]) -> T:
		if self._closed:
			raise RuntimeError("Scope is closed")
		self._check_requirement(key.name)
		entry = self._find(key.name)
		if entry is None:
			raise LookupError(f"Missing service: {key.name}")
		value, owner = entry
		if key.expected_type is not None and not isinstance(value, key.expected_type):
			raise TypeError(f"Service {key.name} does not implement {key.expected_type}")
		if self._parent is not None and owner is not self:
			self._retained[key.name] = value, owner
		return cast(T, value)

	def _check_requirement(self, name: str) -> None:
		if self._requirements is not None and name not in self._requirements and name not in self._services:
			raise ValueError(f"Undeclared service dependency: {name}")

	def _find(self, name: str) -> tuple[object, Scope] | None:
		if self._closing and name in self._retained:
			return self._retained[name]
		entry = self._registry._services.get(name)
		return entry if entry is not None or self._parent is None else self._parent._find(name)

	def provide(self, key: ServiceKey[T], value: T) -> None:
		self._require_open()
		if self._declarations is not None and key.name not in self._declarations:
			raise ValueError(f"Undeclared service provider: {key.name}")
		if key.name in self._registry._services:
			raise ValueError(f"Duplicate service provider: {key.name}")
		if key.expected_type is not None and not isinstance(value, key.expected_type):
			raise TypeError(f"Service {key.name} does not implement {key.expected_type}")
		self._registry._services[key.name] = value, self
		self._retained[key.name] = value, self
		self._published.append((self._registry, key.name))

	def defer(self, cleanup: Cleanup) -> None:
		self._require_open()
		self._effects.append(cleanup)

	def before_close(self, cleanup: Cleanup) -> None:
		"""Stop background work before dependent consumers dispose. 在依赖消费者释放前停止后台工作。"""
		self._require_open()
		self._quiesce_effects.append(cleanup)

	async def quiesce(self) -> None:
		reject_reentrant_close(self._quiesce_marker)
		if self._quiesce_task is None:
			self._quiesce_task = asyncio.create_task(self._quiesce())
		task = self._quiesce_task
		try:
			await asyncio.shield(task)
		finally:
			if task.done():
				self._quiesce_task = None

	async def _quiesce(self) -> None:
		with disposing(self._quiesce_marker):
			self._closing = True
			await self._run_effects(self._quiesce_effects)

	def child(self) -> Scope:
		self._require_open()
		return Scope(self)

	def on(self, event: str, handler: Handler) -> None:
		self._require_open()
		if not event:
			raise ValueError("Event name must not be empty")
		listeners = self._registry._listeners.setdefault(event, [])
		entry = self, handler
		listeners.append(entry)
		self.defer(lambda: listeners.remove(entry))

	def _handlers(self, event: str) -> list[Handler]:
		self._require_open()
		inherited = self._parent._handlers(event) if self._parent is not None and self._registry is self else []
		return inherited + [
			handler for owner, handler in self._registry._listeners.get(event, []) if not owner._closing
		]

	async def emit(self, event: str, payload: object = None) -> None:
		for handler in self._handlers(event):
			await invoke(handler, payload)

	async def parallel(self, event: str, payload: object = None) -> None:
		async with asyncio.TaskGroup() as group:
			for handler in self._handlers(event):
				group.create_task(invoke(handler, payload))

	async def transform(self, event: str, value: T) -> T:
		for handler in self._handlers(event):
			value = await invoke(handler, value)
		return value

	def withdraw(self) -> None:
		"""Withdraw failed activation without discarding cleanup. 撤销失败激活并保留清理职责。"""
		self._closing = True
		for registry, name in self._published:
			if registry._services.get(name, (None, None))[1] is self:
				del registry._services[name]
		self._published.clear()

	async def close(self) -> None:
		reject_reentrant_close(self)
		reject_reentrant_close(self._quiesce_marker)
		if self._closed:
			return
		if self._close_task is None:
			self._close_task = asyncio.create_task(self._dispose())
		task = self._close_task
		try:
			await asyncio.shield(task)
		finally:
			if task.done():
				self._close_task = None

	async def _dispose(self) -> None:
		with disposing(self):
			await self.quiesce()
			await self._dispose_effects()

	async def _dispose_effects(self) -> None:
		self._closing = True
		await self._run_effects(self._effects)
		self.withdraw()
		self._closed = True
		self._retained.clear()
		self._detach()

	def _attach(self, close: Cleanup) -> None:
		if self._parent is not None:
			self._parent._require_open()
			self._detach()
			self._parent._children.append((self, close))
			self._parent.defer(close)

	def _detach(self) -> None:
		"""Release successful child ownership, retain failed children. 成功关闭后解除父持有，失败时保留。"""
		if self._parent is None:
			return
		for entry in tuple(self._parent._children):
			if entry[0] is self:
				self._parent._children.remove(entry)
				if entry[1] in self._parent._effects:
					self._parent._effects.remove(entry[1])

	async def _run_effects(self, effects: list[Cleanup]) -> None:
		errors: list[BaseException] = []
		for effect in reversed(tuple(effects)):
			result = (await asyncio.gather(invoke(effect), return_exceptions=True))[0]
			if isinstance(result, BaseException):
				errors.append(result)
			elif effect in effects:
				effects.remove(effect)
		if errors:
			raise BaseExceptionGroup("Scope cleanup failed", errors)

	def borrows(self, owner: Scope) -> bool:
		return not self._closed and (
			any(provider is owner and provider is not self for _, provider in self._retained.values())
			or any(child.borrows(owner) for child, _ in self._children)
		)

	def _require_open(self) -> None:
		if self._closing or self._closed:
			raise RuntimeError("Scope is closing or closed")

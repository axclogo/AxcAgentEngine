"""Dependency-ordered plugin activation and disposal. 按依赖顺序激活和释放插件。"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Sequence
from typing import TypeVar

from axc_agent_engine.kernel.contracts import Plugin, ServiceKey
from axc_agent_engine.kernel.scope import Scope, disposing, invoke, reject_reentrant_close

T = TypeVar("T")


class Kernel:
	"""Composition machinery with no built-in product services. 不预装产品服务的组合机制。"""

	def __init__(self, parent: Scope | None = None) -> None:
		self.scope = Scope(parent)
		self._plugins: dict[str, tuple[Plugin, Scope]] = {}
		self._pending: list[Scope] = []
		self._mutating = False
		self._closing = False
		self._close_task: asyncio.Task | None = None
		self.scope._attach(self.close)

	def require(self, key: ServiceKey[T]) -> T:
		return self.scope.require(key)

	def child(self) -> Kernel:
		self.scope._require_open()
		return Kernel(self.scope)

	def _order(self, plugins: Sequence[Plugin]) -> list[Plugin]:
		self.scope._require_open()
		if self._closing or self._mutating or self._pending:
			raise RuntimeError("Plugin mutation or failed activation cleanup is pending")
		self._validate_plugins(plugins)
		ordered: list[Plugin] = []
		remaining = list(plugins)
		available = set(self.scope._services)
		local = {key.name for plugin in plugins for key in plugin.provides}
		active = set(self._plugins)
		while remaining:
			ready = [
				p
				for p in remaining
				if all(k.name in available or k.name not in local and self.scope._find(k.name) for k in p.requires)
				and set(p.manifest.dependencies) <= active
			]
			if not ready:
				raise ValueError(f"Missing or cyclic service dependencies: {[p.id for p in remaining]}")
			for plugin in ready[:1]:
				ordered.append(plugin)
				active.add(plugin.id)
				remaining.remove(plugin)
				available.update(key.name for key in plugin.provides)
		return ordered

	def _validate_plugins(self, plugins: Sequence[Plugin]) -> None:
		names = set(self._plugins)
		providers = set(self.scope._services)
		for plugin in plugins:
			if plugin.id in names:
				raise ValueError(f"Duplicate plugin: {plugin.id}")
			names.add(plugin.id)
			for key in plugin.provides:
				if key.name in providers:
					raise ValueError(f"Duplicate service provider: {key.name}")
				providers.add(key.name)
		for plugin in plugins:
			missing = set(plugin.manifest.dependencies) - names
			if missing:
				raise ValueError(f"Missing plugin dependencies for {plugin.id}: {sorted(missing)}")
			for dependency in plugin.manifest.dependencies:
				if dependency in self._plugins and self._plugins[dependency][1]._closing:
					raise RuntimeError(f"Plugin dependency is closing: {dependency}")

	def _begin(self, plugin: Plugin) -> Scope:
		scope = Scope(self.scope)
		scope._registry = self.scope
		scope._declarations = {key.name for key in plugin.provides}
		scope._requirements = {key.name for key in (*plugin.requires, *plugin.provides)}
		self._plugins[plugin.id] = plugin, scope
		for key in plugin.requires:
			self.scope._check_requirement(key.name)
			scope.require(key)
			entry = scope._find(key.name)
			if entry is not None and entry[1]._closing:
				raise RuntimeError(f"Service provider is closing: {key.name}")
		return scope

	def _verify(self, plugin: Plugin, scope: Scope) -> None:
		for key in plugin.provides:
			if self.scope._services.get(key.name, (None, None))[1] is not scope:
				raise ValueError(f"Plugin {plugin.id} did not provide {key.name}")
			scope.require(key)

	def _withdraw(self, names: list[str]) -> None:
		for name in reversed(names):
			_, scope = self._plugins.pop(name)
			scope.withdraw()
			self._pending.append(scope)

	def mount_sync(self, plugins: Sequence[Plugin]) -> None:
		"""Synchronous setup; deferred rollback remains owned until close. 同步装配，延期回滚由关闭流程负责。"""
		ordered = self._order(plugins)
		started: list[str] = []
		complete = False
		self._mutating = True
		try:
			for plugin in ordered:
				started.append(plugin.id)
				scope = self._begin(plugin)
				result = plugin.setup(scope)
				if inspect.isawaitable(result):
					if inspect.iscoroutine(result):
						result.close()
					raise TypeError("mount_sync requires synchronous setup; use await mount")
				if result is not None:
					raise TypeError("Plugin setup must return None")
				self._verify(plugin, scope)
			complete = True
		finally:
			if not complete:
				self._withdraw(started)
			self._mutating = False

	async def mount(self, plugins: Sequence[Plugin]) -> None:
		ordered = self._order(plugins)
		started: list[str] = []
		self._mutating = True
		try:
			for plugin in ordered:
				started.append(plugin.id)
				activation = asyncio.create_task(self._activate(plugin))
				try:
					result = (await asyncio.gather(activation, return_exceptions=True))[0]
				except asyncio.CancelledError as cancellation:
					result = cancellation if activation.cancelled() else activation.exception()
					if result is None:
						result = cancellation
				if isinstance(result, BaseException):
					self._withdraw(started)
					await self._rollback(result)
		finally:
			self._mutating = False

	async def _activate(self, plugin: Plugin) -> None:
		scope = self._begin(plugin)
		if await invoke(plugin.setup, scope) is not None:
			raise TypeError("Plugin setup must return None")
		self._verify(plugin, scope)

	async def _rollback(self, original: BaseException) -> None:
		try:
			result = (await asyncio.gather(self._cleanup_pending(), return_exceptions=True))[0]
		except asyncio.CancelledError as cancellation:
			raise BaseExceptionGroup("Activation failed and rollback interrupted", [original, cancellation]) from None
		if isinstance(result, BaseException):
			raise BaseExceptionGroup("Activation and rollback failed", [original, result])
		raise original

	async def _cleanup_pending(self) -> None:
		for scope in tuple(self._pending):
			await scope.close()
			self._pending.remove(scope)

	async def unmount(self, name: str) -> None:
		if self._mutating:
			raise RuntimeError("Plugin mutation is pending")
		plugin, scope = self._plugins[name]
		provided = {key.name for key in plugin.provides}
		users = self._dependants(scope, provided)
		if users:
			raise ValueError(f"Plugin {name} has active dependants: {users}")
		self._mutating = True
		try:
			await scope.close()
			del self._plugins[name]
		finally:
			self._mutating = False

	def _dependants(self, owner: Scope, names: set[str]) -> list[str]:
		users = []
		owner_id = next(name for name, (_, scope) in self._plugins.items() if scope is owner)
		for plugin, scope in self._plugins.values():
			if scope is owner:
				continue
			if (
				any(
					key.name in names and (entry := scope._find(key.name)) and entry[1] is owner
					for key in plugin.requires
				)
				or scope.borrows(owner)
				or owner_id in plugin.manifest.dependencies
			):
				users.append(plugin.id)
		if any(child is not owner and child.borrows(owner) for child, _ in self.scope._children):
			users.append("child scope")
		return users

	async def close(self) -> None:
		reject_reentrant_close(self)
		if self._close_task is None:
			self._close_task = asyncio.create_task(self._shutdown())
		task = self._close_task
		try:
			await asyncio.shield(task)
		finally:
			if task.done():
				self._close_task = None

	async def _shutdown(self) -> None:
		with disposing(self):
			await self._close_owned()

	async def _close_owned(self) -> None:
		if self._mutating:
			raise RuntimeError("Plugin mutation is pending")
		self._closing = True
		self.scope._closing = True
		await self._cleanup_pending()
		await self.scope.quiesce()
		for _, scope in reversed(tuple(self._plugins.values())):
			await scope.quiesce()
		for scope, close in reversed(tuple(self.scope._children)):
			if scope._registry is scope:
				await invoke(close)
		for name in reversed(tuple(self._plugins)):
			await self.unmount(name)
		await self.scope.close()

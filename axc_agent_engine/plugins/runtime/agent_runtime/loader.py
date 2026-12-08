"""Validate plugin dependencies and manage initialization. 校验依赖并管理插件生命周期。"""

import asyncio
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from typing import Never, TypeVar

from axc_agent_engine.extensions.base import BasePlugin, validate_behavior_manifest
from axc_agent_engine.extensions.config_schema import validate_plugin_config
from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.extensions.errors import ConfigError, ExecutionTimeoutError, PluginInitError
from axc_agent_engine.extensions.registry import PluginRegistryPort
from axc_agent_engine.extensions.resources import DeclaredResourceRegistry
from axc_agent_engine.kernel import Kernel, Plugin, Scope
from axc_agent_engine.kernel.contracts import Cleanup

_PluginT = TypeVar("_PluginT", BasePlugin, type[BasePlugin])


def _prepare(configs: dict[str, dict], registry: PluginRegistryPort) -> list[BasePlugin]:
	active = []
	for name, config in configs.items():
		plugin = registry.create_plugin(name)
		if plugin is None:
			raise PluginInitError(f"Plugin {name} is configured but not registered")
		try:
			validate_plugin_config(name, config, registry.get_plugin_config_schema(name))
		except ConfigError:
			raise
		except ValueError as exc:
			raise PluginInitError(f"Plugin {name} config validation failed: {exc}") from exc
		if config.get("enabled", False):
			active.append(plugin)
	_validate_dependencies(active)
	return active


class BehaviorPlugins(list[BasePlugin]):
	"""Fixed per-Agent bindings with kernel-owned individual scopes. 每个 Agent 固定绑定、每插件由基座独立管理。"""

	def __init__(self, plugins: list[BasePlugin], parent: Scope | None, release: Cleanup | None = None) -> None:
		super().__init__(plugins)
		self._kernel = Kernel(parent)
		self._owner = parent
		self._release = release
		if release is not None:
			self._kernel.scope.defer(release)

	def mount(self, configs: dict[str, dict], ctx: PluginContext) -> None:
		descriptors = [
			Plugin(
				plugin.manifest,
				partial(self._setup, plugin, configs[plugin.name], ctx),
				services=plugin.services,
			)
			for plugin in self
		]
		self._kernel.mount_sync(descriptors)

	def _setup(self, plugin: BasePlugin, config: dict, ctx: PluginContext, scope: Scope) -> None:
		scope.defer(partial(self._close_one, plugin))
		complete = False
		try:
			resources = DeclaredResourceRegistry(
				ctx.resources, plugin.required_resources, plugin.optional_resources_for(config)
			)
			plugin_ctx = replace(ctx, capabilities=scope, resources=resources)
			plugin._plugin_ctx = plugin_ctx
			plugin._set_declaration_context(config)
			plugin.initialize(config, plugin_ctx)
			complete = True
		finally:
			error = sys.exception()
			if not complete and isinstance(error, Exception) and not isinstance(error, ConfigError):
				raise PluginInitError(f"Plugin {plugin.name} initialization failed: {error}") from error

	def verify_owner(self, owner: Scope, release: Cleanup | None) -> None:
		if release is not None and release != self._release:
			owner.defer(release)
			raise ValueError("An owned behavior collection cannot replace its resource owner")
		if owner is not self._owner:
			raise ValueError("An owned behavior collection cannot be adopted by another scope")

	async def _close_one(self, plugin: BasePlugin) -> None:
		await _close_behavior(plugin)
		list.remove(self, plugin)

	async def close(self) -> None:
		await self._kernel.close()
		list.clear(self)

	def _reject_mutation(self, *args: object, **kwargs: object) -> Never:
		raise RuntimeError("Behavior bindings are fixed; close the Agent before replacing plugins")

	append = extend = insert = pop = remove = clear = _reject_mutation
	__setitem__ = __delitem__ = __iadd__ = __imul__ = sort = reverse = _reject_mutation


def adopt_plugins(plugins: list[BasePlugin], scope: Scope, release: Cleanup | None = None) -> BehaviorPlugins:
	"""Transfer explicitly supplied instances to kernel ownership. 把显式传入的实例交由基座拥有。"""
	if isinstance(plugins, BehaviorPlugins):
		plugins.verify_owner(scope, release)
		return plugins
	owned = BehaviorPlugins([], scope, release)
	ordered = list(plugins)
	_validate_dependencies(ordered)
	if any(plugin.manifest.provides for plugin in ordered):
		raise PluginInitError("Service-providing behavior plugins require initialization through the registry")
	list.extend(owned, ordered)

	def setup(plugin: BasePlugin, owner: Scope) -> None:
		owner.defer(partial(owned._close_one, plugin))

	owned._kernel.mount_sync(
		[
			Plugin(
				plugin.manifest,
				partial(setup, plugin),
				services=plugin.services,
			)
			for plugin in ordered
		]
	)
	return owned


async def _close_behavior(plugin: BasePlugin) -> None:
	deadline = asyncio.timeout(5.0)
	async with deadline:
		try:
			await plugin.close()
		except asyncio.CancelledError as exc:
			if deadline.expired():
				raise ExecutionTimeoutError(f"Plugin {plugin.name} close exceeded 5 seconds") from exc
			raise
	if deadline.expired():
		raise ExecutionTimeoutError(f"Plugin {plugin.name} close exceeded 5 seconds")


class PluginCleanup:
	"""Retain rollback ownership until every resource closes. 所有资源关闭前保留回滚归属。"""

	def __init__(self, plugins: BehaviorPlugins, *, schedule: bool = True) -> None:
		self.plugins = plugins
		self.task: asyncio.Task | None = asyncio.create_task(plugins.close()) if schedule else None
		if self.task is not None:
			self.task.add_done_callback(self._observe)

	@staticmethod
	def _observe(task: asyncio.Task) -> None:
		if not task.cancelled():
			task.exception()

	async def finish(self) -> None:
		if self.task is None:
			self.task = asyncio.create_task(self.plugins.close())
		task = self.task
		try:
			await asyncio.shield(task)
		finally:
			if task.done() and self.task is task:
				self.task = None


@contextmanager
def initialized_plugins(
	configs: dict[str, dict],
	ctx: PluginContext,
	registry: PluginRegistryPort,
	pending: set[PluginCleanup] | None = None,
	release: Cleanup | None = None,
) -> Iterator[BehaviorPlugins]:
	"""Roll back initialization and binding failures. 初始化或绑定失败时逆序释放资源。"""
	if pending is None:
		try:
			asyncio.get_running_loop()
		except RuntimeError:
			pass
		else:
			raise RuntimeError("Async plugin loading requires a rollback owner; use AgentTemplate")
	started = BehaviorPlugins([], ctx.capabilities, release)
	complete = False
	try:
		list.extend(started, _prepare(configs, registry))
		started.mount(configs, ctx)
		yield started
		complete = True
	finally:
		original = sys.exception()
		if not complete and original is not None:
			_rollback_plugins(started, pending, original)


def _rollback_plugins(started: BehaviorPlugins, pending: set[PluginCleanup] | None, original: BaseException) -> None:
	try:
		asyncio.get_running_loop()
	except RuntimeError:
		try:
			asyncio.run(started.close())
		except (BaseExceptionGroup, asyncio.CancelledError) as cleanup:
			if pending is not None:
				pending.add(PluginCleanup(started, schedule=False))
			raise BaseExceptionGroup("Plugin initialization and rollback failed", [original, cleanup]) from None
	else:
		if pending is None:
			raise RuntimeError("Async plugin loading requires a rollback owner; use AgentTemplate") from original
		pending.add(PluginCleanup(started))


def load_plugins(plugins_config: dict[str, dict], ctx: PluginContext, registry: PluginRegistryPort) -> BehaviorPlugins:
	with initialized_plugins(plugins_config, ctx, registry) as plugins:
		return plugins


def _phase_order(phase: str) -> int:
	"""Order independent plugins by phase. 对无依赖关系的插件按阶段排序。"""
	return {"pre": 0, "core": 1, "post": 2}.get(phase, 1)


def _validate_dependencies(plugins: list[_PluginT]) -> None:
	"""Use the kernel graph for both discovery and activation. 发现和激活统一使用基座依赖图。"""
	for plugin in plugins:
		validate_behavior_manifest(plugin)
	names = {plugin.name for plugin in plugins}
	for plugin in plugins:
		for dependency in plugin.depends_on:
			if dependency not in names:
				raise PluginInitError(f"Plugin {plugin.name} depends on {dependency} which is not loaded")
	ordered: list[_PluginT] = []

	def register(plugin: _PluginT, scope: Scope) -> None:
		ordered.append(plugin)

	graph = Kernel()
	descriptors = [
		Plugin(
			replace(p.manifest, provides=(), requires=()),
			partial(register, p),
		)
		for p in sorted(plugins, key=lambda p: (_phase_order(p.phase), p.priority))
	]
	try:
		graph.mount_sync(descriptors)
	except ValueError as error:
		raise PluginInitError(f"Circular plugin dependency or invalid registration: {error}") from error
	plugins[:] = ordered

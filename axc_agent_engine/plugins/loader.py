"""Validate plugin dependencies and manage initialization. 校验依赖并管理插件生命周期。"""

import asyncio
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TypeVar

from axc_agent_engine.core.errors import ConfigValueError, PluginInitError
from axc_agent_engine.plugins.base import BasePlugin
from axc_agent_engine.plugins.config_schema import normalize_plugin_config_schema, validate_plugin_config
from axc_agent_engine.plugins.context import PluginContext
from axc_agent_engine.plugins.registry import PluginRegistry

logger = logging.getLogger(__name__)
_PluginT = TypeVar("_PluginT", BasePlugin, type[BasePlugin])


def _prepare(configs: dict[str, dict], registry: PluginRegistry) -> list[BasePlugin]:
	active = []
	for name, config in configs.items():
		plugin = registry.create(name)
		if plugin is None:
			raise PluginInitError(f"Plugin {name} is configured but not registered")
		try:
			schema = normalize_plugin_config_schema(
				plugin.config_schema, plugin_name=name, display_name=plugin.display_name
			)
			validate_plugin_config(name, config, schema)
		except ConfigValueError:
			raise
		except ValueError as exc:
			raise PluginInitError(f"Plugin {name} config validation failed: {exc}") from exc
		if config.get("enabled", False):
			active.append(plugin)
	_validate_dependencies(active)
	return active


async def close_plugins(plugins: list[BasePlugin]) -> None:
	"""Retain failed resources and report all cleanup errors. 保留失败资源并上报全部清理错误。"""
	errors: list[BaseException] = []
	for plugin in reversed(tuple(plugins)):
		result = await asyncio.gather(asyncio.wait_for(plugin.close(), timeout=5.0), return_exceptions=True)
		if isinstance(result[0], BaseException):
			result[0].add_note(f"Plugin cleanup: {plugin.name}")
			errors.append(result[0])
		else:
			plugins.remove(plugin)
	if errors:
		raise BaseExceptionGroup("Plugin cleanup failed", errors)


class PluginCleanup:
	"""Retain rollback ownership until every resource closes. 所有资源关闭前保留回滚归属。"""

	def __init__(self, plugins: list[BasePlugin], *, schedule: bool = True) -> None:
		self.plugins = plugins
		self.task: asyncio.Task | None = asyncio.create_task(close_plugins(plugins)) if schedule else None
		if self.task is not None:
			self.task.add_done_callback(self._observe)

	@staticmethod
	def _observe(task: asyncio.Task) -> None:
		if not task.cancelled():
			task.exception()

	async def finish(self) -> None:
		if self.task is None:
			self.task = asyncio.create_task(close_plugins(self.plugins))
		task = self.task
		try:
			await asyncio.shield(task)
		finally:
			if task.done() and self.task is task:
				self.task = None


@contextmanager
def initialized_plugins(
	configs: dict[str, dict], ctx: PluginContext, registry: PluginRegistry, pending: set[PluginCleanup] | None = None
) -> Iterator[list[BasePlugin]]:
	"""Roll back initialization and binding failures. 初始化或绑定失败时逆序释放资源。"""
	plugins = _prepare(configs, registry)
	if pending is None:
		try:
			asyncio.get_running_loop()
		except RuntimeError:
			pass
		else:
			raise RuntimeError("Async plugin loading requires a rollback owner; use AgentTemplate")
	started = []
	try:
		for plugin in plugins:
			started.append(plugin)
			try:
				plugin.initialize(configs[plugin.name], ctx)
			except ConfigValueError:
				raise
			except Exception as exc:
				raise PluginInitError(f"Plugin {plugin.name} initialization failed: {exc}") from exc
		yield plugins
	except BaseException as original:
		try:
			asyncio.get_running_loop()
		except RuntimeError:
			try:
				asyncio.run(close_plugins(started))
			except (BaseExceptionGroup, asyncio.CancelledError) as cleanup:
				if pending is not None:
					pending.add(PluginCleanup(started, schedule=False))
				raise BaseExceptionGroup("Plugin initialization and rollback failed", [original, cleanup]) from None
		else:
			if pending is None:
				raise RuntimeError("Async plugin loading requires a rollback owner; use AgentTemplate") from original
			pending.add(PluginCleanup(started))
		raise


def load_plugins(plugins_config: dict[str, dict], ctx: PluginContext, registry: PluginRegistry) -> list[BasePlugin]:
	with initialized_plugins(plugins_config, ctx, registry) as plugins:
		return plugins


def _phase_order(phase: str) -> int:
	"""Order independent plugins by phase. 对无依赖关系的插件按阶段排序。"""
	return {"pre": 0, "core": 1, "post": 2}.get(phase, 1)


def _validate_dependencies(plugins: list[_PluginT]) -> None:
	"""Sort dependencies before dependants and reject cycles. 将依赖排在调用方前并检测依赖环。"""
	name_to_plugin = {p.name: p for p in plugins}
	in_degree: dict[str, int] = {p.name: 0 for p in plugins}
	graph: dict[str, list[str]] = {p.name: [] for p in plugins}
	for plugin in plugins:
		for dep in plugin.depends_on:
			if dep not in name_to_plugin:
				raise PluginInitError(f"Plugin {plugin.name} depends on {dep} which is not loaded")
			graph[dep].append(plugin.name)
			in_degree[plugin.name] += 1
	queue = [name for name, deg in in_degree.items() if deg == 0]
	sorted_names: list[str] = []
	while queue:
		queue.sort(key=lambda n: (_phase_order(name_to_plugin[n].phase), name_to_plugin[n].priority))
		node = queue.pop(0)
		sorted_names.append(node)
		for neighbor in graph[node]:
			in_degree[neighbor] -= 1
			if in_degree[neighbor] == 0:
				queue.append(neighbor)
	if len(sorted_names) != len(plugins):
		remaining = [name for name, degree in in_degree.items() if degree]
		raise PluginInitError(f"Circular plugin dependency detected among: {remaining}")
	plugins[:] = [name_to_plugin[n] for n in sorted_names]

"""Engine — Agent template loading and runtime infrastructure.
中文：Agent 模板加载与运行基础设施。

English: Owns shared services and plugin registry; Agent instances receive
their own model objects during template instantiation.
中文：Engine 持有共享服务和插件注册表，Agent 实例在模板实例化时接收自己的模型对象。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from sys import exception
from typing import Any

import yaml
from pydantic import ValidationError

from axc_agent_engine.extensions.agent import AgentDefinition, AgentResources, AgentScheduling
from axc_agent_engine.extensions.agent_ports import AgentPort
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.compaction import CompactionState
from axc_agent_engine.extensions.context import PluginContext, agent_info_from_runtime, model_info_from_models
from axc_agent_engine.extensions.errors import ConfigError, PluginInitError, SchemaError
from axc_agent_engine.extensions.events import Event
from axc_agent_engine.extensions.execution import ExecutionPorts, ExecutionServices
from axc_agent_engine.extensions.host import ConcurrencyConfig, HostServices, HostStorage
from axc_agent_engine.extensions.model_provider import LLMProvider
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.registry import PluginRegistryPort
from axc_agent_engine.extensions.resources import ResourceRegistry, ensure_resource_registry
from axc_agent_engine.extensions.run_context import dict_or_empty
from axc_agent_engine.extensions.runtime_ports import ToolRegistryPort
from axc_agent_engine.extensions.runtime_services import (
	AGENT_FACTORY,
	AGENT_LOOKUP,
	SESSION_FACTORY,
	TOOL_REGISTRY_FACTORY,
)
from axc_agent_engine.extensions.schema import AgentConfig
from axc_agent_engine.extensions.tool_names import ToolNameMappingConfig
from axc_agent_engine.kernel import Kernel, Plugin, Scope, load_manifest
from axc_agent_engine.plugin_support.concurrency import ExecutionLimiter
from axc_agent_engine.plugins.agent_runtime.input import PassthroughInputProvider
from axc_agent_engine.plugins.agent_runtime.loader import PluginCleanup, initialized_plugins
from axc_agent_engine.plugins.agent_runtime.registry import PluginRegistry
from axc_agent_engine.plugins.agent_runtime.runtime.run_control import RunControlRegistry

logger = logging.getLogger(__name__)


class AgentConfigLoader:
	def load(self, yaml_path: str) -> tuple[Path, AgentConfig, str]:
		path = Path(yaml_path)
		if not path.exists():
			raise ConfigError(f"Agent YAML 不存在: {yaml_path}")
		try:
			raw = yaml.safe_load(path.read_text(encoding="utf-8"))
		except yaml.YAMLError as e:
			raise SchemaError(f"YAML 解析失败: {e}") from e
		try:
			config = AgentConfig(**raw)
		except (ValidationError, TypeError) as e:
			raise SchemaError(f"Agent YAML 校验失败: {e}") from e
		return path, config, _system_prompt(config, path)


class AgentHost:
	"""Agent 执行引擎。

	English: Agent execution engine used by hosts to load, run, and unload agents.
	"""

	def __init__(
		self,
		*,
		kernel: Kernel,
		resources: dict[str, object] | ResourceRegistry | None = None,
		concurrency: ConcurrencyConfig | None = None,
		plugin_registry: PluginRegistryPort | None = None,
		services: HostServices | None = None,
	) -> None:
		services = services if services is not None else HostServices()
		if services.kernel is not None:
			raise ValueError(
				"AgentHost requires its kernel directly; HostServices.kernel belongs to bundle composition"
			)
		execution = services.execution if services.execution is not None else ExecutionPorts()
		storage = services.storage if services.storage is not None else HostStorage()
		self.events: asyncio.Queue[Event] = asyncio.Queue()
		self._config_loader = AgentConfigLoader()
		self._bind_host_ports(services, storage, execution)
		self._resources = ensure_resource_registry(resources)
		self._run_control = RunControlRegistry()
		self._concurrency = concurrency or ConcurrencyConfig()
		self._plugin_registry = PluginRegistry() if plugin_registry is None else plugin_registry
		self._engine_limiter = ExecutionLimiter(
			self._concurrency.max_engine_concurrent_runs,
			self._concurrency.queue_timeout,
			name="engine",
		)
		self._execution_services = ExecutionServices(
			event_queue=self.events,
			artifact_store=execution.artifact_store,
			message_bus=execution.message_bus,
			audit_sink=execution.audit_sink,
			checkpoint_store=execution.checkpoint_store,
			command_executor=execution.command_executor,
			policy_evaluator=execution.policy_evaluator,
			run_control=self._run_control,
		)
		self._agents: dict[str, AgentPort] = {}
		self._closed = False
		self._close_task: asyncio.Task | None = None
		self._pending_plugin_closes: set[PluginCleanup] = set()
		self._pending_scopes: set[Scope] = set()
		self._bind_kernel(kernel)

	def _bind_kernel(self, kernel: Kernel) -> None:
		self._kernel = kernel
		host = Plugin(
			load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="host"),
			self._provide_host,
			services=(AGENT_LOOKUP, AGENT_FACTORY, SESSION_FACTORY, TOOL_REGISTRY_FACTORY),
		)
		kernel.mount_sync((host,))
		self._execution_services.capabilities = kernel.scope

	def _provide_host(self, scope: Scope) -> None:
		scope.provide(AGENT_LOOKUP, self.get_agent)
		scope.before_close(self._finish_plugin_closes)
		scope.defer(self._close_resources)

	def _bind_host_ports(self, services: HostServices, storage: HostStorage, execution: ExecutionPorts) -> None:
		self._kv_store = storage.kv_store
		self._message_persistence = storage.message_persistence
		self._span_store = storage.span_store
		self._message_bus = execution.message_bus
		self._artifact_store = execution.artifact_store
		self._workflow_runtime_factory = services.workflow_runtime_factory
		self._input_provider = (
			PassthroughInputProvider() if services.input_provider is None else services.input_provider
		)

	async def get_compaction_state(self, agent_name: str, session_id: str) -> CompactionState | None:
		return await self._compaction_operation("get_compaction_state", agent_name, session_id)

	async def compact_session(self, agent_name: str, session_id: str) -> CompactionState:
		state = await self._compaction_operation("compact_session", agent_name, session_id)
		if state is None:
			raise RuntimeError("Compaction did not produce a boundary")
		return state

	async def _compaction_operation(self, operation: str, agent_name: str, session_id: str) -> CompactionState | None:
		agent = self.get_agent(agent_name)
		if agent is None:
			raise ValueError(f"Agent is not loaded: {agent_name}")
		result = await agent.call_host_operation(operation, session_id)
		if result is not None and not isinstance(result, CompactionState):
			raise TypeError("Compaction operation must return CompactionState or None")
		return result

	@property
	def capabilities(self) -> Scope:
		"""Explicit service access for host extensions. 宿主扩展的显式服务入口。"""
		return self._kernel.scope

	@property
	def resources(self) -> ResourceRegistry:
		"""Resources shared with plugins. 注入插件的共享资源。"""
		return self._resources

	@property
	def plugin_registry(self) -> PluginRegistryPort:
		"""Plugins allowed by this host. 宿主允许加载的插件。"""
		return self._plugin_registry

	def load_agent_template(self, yaml_path: str) -> AgentTemplate:
		"""Load Agent YAML as a reusable template without binding models or plugins.
		中文：加载 Agent YAML 为可复用模板，不绑定模型或插件。"""
		path, config, system_prompt = self._config_loader.load(yaml_path)
		return AgentTemplate(self, path, config, system_prompt)

	def _instantiate_agent(
		self,
		template: AgentTemplate,
		models: AgentModels,
		mounts: dict[str, object] | ResourceRegistry | None = None,
		metadata: dict[str, Any] | None = None,
		overrides: dict[str, Any] | None = None,
	) -> AgentPort:
		config, system_prompt = template._materialize(overrides)
		if self._closed:
			raise RuntimeError("Engine is closed")
		if config.name in self._agents:
			raise ConfigError(f"Agent is already loaded: {config.name}; unload it before replacement")
		resources = self._build_instance_resources(mounts)
		agent_default = models.default
		scope = self._kernel.scope.child()
		self._pending_scopes.add(scope)
		plugin_ctx = self._plugin_context(config, models, resources, scope)
		# Plugins can register tools during initialization. 插件可在初始化阶段注册工具。
		registry = self._kernel.require(TOOL_REGISTRY_FACTORY)(
			name_mapping=self._provider_tool_name_mapping(agent_default)
		)
		plugin_ctx.tool_registry = registry
		plugins_raw = {k: v.model_dump() for k, v in config.plugins.items()}
		with self._initialized_plugins(plugins_raw, plugin_ctx) as active_plugins:
			agent = self._kernel.require(AGENT_FACTORY)(
				plugins=active_plugins,
				definition=AgentDefinition(
					name=config.name,
					description=config.description,
					system_prompt=system_prompt,
					runtime=config.runtime,
					metadata=dict_or_empty(metadata, "metadata"),
				),
				models=AgentModels(default=agent_default, fallback=models.fallback, utility=models.utility_or_default),
				resources=self._agent_resources(config, registry, scope),
			)
			if agent.strategy_name in plugins_raw and not plugins_raw[agent.strategy_name]["enabled"]:
				raise PluginInitError(f"Execution strategy {agent.strategy_name} is disabled")
			self._agents[config.name] = agent
			self._pending_scopes.discard(scope)
		return agent

	@contextmanager
	def _initialized_plugins(self, configs: dict, ctx: PluginContext) -> Iterator[list[BasePlugin]]:
		pending: set[PluginCleanup] = set()
		assert ctx.tool_registry is not None
		try:
			with initialized_plugins(configs, ctx, self._plugin_registry, pending, ctx.tool_registry.close) as plugins:
				yield plugins
		finally:
			self._pending_plugin_closes.update(pending)

	def _agent_resources(self, config: AgentConfig, registry: ToolRegistryPort, scope: Scope) -> AgentResources:
		return AgentResources(
			scope=scope,
			session_manager=self._kernel.require(SESSION_FACTORY)(config.name, persistence=self._message_persistence),
			registry=registry,
			services=replace(self._execution_services, capabilities=scope),
			input_provider=self._input_provider,
			scheduling=AgentScheduling(
				workflow_runtime=self._workflow_runtime_factory() if self._workflow_runtime_factory else None,
				engine_limiter=self._engine_limiter,
			),
		)

	def _plugin_context(
		self, config: AgentConfig, models: AgentModels, resources: ResourceRegistry, scope: Scope
	) -> PluginContext:
		return PluginContext(
			capabilities=scope,
			default_model=models.default,
			fallback_model=models.fallback,
			utility_model=models.utility_or_default,
			kv_store=self._kv_store,
			message_persistence=self._message_persistence,
			span_store=self._span_store,
			message_bus=self._message_bus,
			artifact_store=self._artifact_store,
			resources=resources,
			workspace=config.runtime.workspace,
			agent_getter=self.get_agent,
			agent_lister=self.list_agents,
			model_info=model_info_from_models(models.default, models.fallback, models.utility_or_default),
			agent_info=agent_info_from_runtime(
				name=config.name,
				description=config.description,
				workspace=config.runtime.workspace,
				strategy=config.runtime.strategy,
			),
		)

	def get_agent(self, name: str) -> AgentPort | None:
		return self._agents.get(name)

	def list_agents(self) -> list[AgentPort]:
		return list(self._agents.values())

	def cancel_run(self, run_id: str, reason: str = "cancelled") -> bool:
		"""Cancel a running execution by run_id.
		中文：按 run_id 取消正在运行的执行。"""
		return self._run_control.cancel(run_id, reason)

	async def unload_agent(self, name: str) -> None:
		agent = self._agents.get(name)
		if agent is not None:
			await agent.close()
			if self._agents.get(name) is agent:
				self._agents.pop(name)

	async def close(self) -> None:
		"""Stop task workers, close agents and await pending rollback. 停止任务执行、关闭 Agent 并等待回滚。"""
		self._stop_admission()
		if self._close_task is None or self._close_task.done() and self._close_task.exception() is not None:
			self._close_task = asyncio.create_task(self._kernel.close())
		await asyncio.shield(self._close_task)

	def _stop_admission(self) -> None:
		for agent in self._agents.values():
			agent.check_shutdown()
		for agent in self._agents.values():
			agent.stop_admission()
		self._closed = True

	async def _close_resources(self) -> None:
		self._stop_admission()
		operations = [self.unload_agent(name) for name in tuple(self._agents)]
		operations.append(self._finish_plugin_closes())
		results = await asyncio.gather(*operations, return_exceptions=True)
		errors = [error for error in results if isinstance(error, BaseException)]
		if errors:
			raise BaseExceptionGroup("Engine cleanup failed", errors)

	async def _finish_plugin_closes(self) -> None:
		pending = tuple(self._pending_plugin_closes)
		results = await asyncio.gather(*(cleanup.finish() for cleanup in pending), return_exceptions=True)
		errors = []
		for cleanup, result in zip(pending, results):
			if isinstance(result, BaseException):
				errors.append(result)
			else:
				self._pending_plugin_closes.discard(cleanup)
		if errors:
			raise BaseExceptionGroup("Plugin rollback failed", errors)
		for scope in tuple(self._pending_scopes):
			await scope.close()
			self._pending_scopes.discard(scope)

	@staticmethod
	def _provider_tool_name_mapping(provider: LLMProvider) -> ToolNameMappingConfig | None:
		config = getattr(provider, "tool_name_mapping", None)
		return config if isinstance(config, ToolNameMappingConfig) else None

	def _build_instance_resources(self, mounts: dict[str, object] | ResourceRegistry | None) -> ResourceRegistry:
		resources = self._resources.as_dict()
		if isinstance(mounts, ResourceRegistry):
			resources.update(mounts.as_dict())
		elif mounts:
			resources.update(mounts)
		return ResourceRegistry(resources)


class AgentTemplate:
	"""Reusable Agent YAML template.
	中文：可复用的 Agent YAML 模板。

		Plugins and model objects are bound only when instantiate() is called.
	中文：插件和模型对象只在 instantiate() 调用时绑定。
	"""

	def __init__(self, engine: AgentHost, path: Path, config: AgentConfig, system_prompt: str) -> None:
		self._engine = engine
		self.path = path
		self.config = config
		self.system_prompt = system_prompt

	def instantiate(
		self,
		*,
		models: AgentModels,
		mounts: dict[str, object] | ResourceRegistry | None = None,
		metadata: dict[str, Any] | None = None,
		overrides: dict[str, Any] | None = None,
	) -> AgentPort:
		return self._engine._instantiate_agent(
			self,
			models=models,
			mounts=mounts,
			metadata=metadata,
			overrides=overrides,
		)

	async def instantiate_async(
		self,
		*,
		models: AgentModels,
		mounts: dict[str, object] | ResourceRegistry | None = None,
		metadata: dict[str, Any] | None = None,
		overrides: dict[str, Any] | None = None,
	) -> AgentPort:
		"""Finish pending rollback before a failed bind returns. 绑定失败时等待异步回滚完成。"""
		complete = False
		try:
			agent = self.instantiate(models=models, mounts=mounts, metadata=metadata, overrides=overrides)
			complete = True
			return agent
		finally:
			if not complete:
				original = exception()
				assert original is not None
				cleanup = (await asyncio.gather(self._engine._finish_plugin_closes(), return_exceptions=True))[0]
				if isinstance(cleanup, BaseException):
					raise BaseExceptionGroup("Agent initialization and rollback failed", [original, cleanup]) from None

	def _materialize(self, overrides: dict[str, Any] | None = None) -> tuple[AgentConfig, str]:
		raw = self.config.model_dump()
		if overrides:
			_apply_overrides(raw, overrides)
		try:
			config = AgentConfig(**raw)
		except (ValidationError, TypeError) as e:
			raise SchemaError(f"Agent overrides 校验失败: {e}") from e
		return config, _system_prompt(config, self.path)


def _system_prompt(config: AgentConfig, path: Path) -> str:
	if config.system_prompt or not config.system_prompt_file:
		return config.system_prompt
	prompt_path = path.parent / config.system_prompt_file
	try:
		return prompt_path.read_text(encoding="utf-8")
	except FileNotFoundError as exc:
		raise ConfigError(f"system_prompt_file 不存在: {prompt_path}") from exc


def _apply_overrides(raw: dict[str, Any], overrides: dict[str, Any]) -> None:
	for path, value in overrides.items():
		path = str(path)
		if not _is_yaml_value(value):
			raise SchemaError("Agent overrides only accept YAML-serializable values; bind runtime objects with mounts")
		parts = str(path).split(".")
		if not parts or any(not part for part in parts):
			raise SchemaError(f"Invalid override path: {path}")
		if parts[0] not in raw:
			raise SchemaError(f"Unknown override root: {parts[0]}")
		target: dict[str, Any] = raw
		for index, part in enumerate(parts[:-1]):
			next_target = target.get(part)
			if next_target is None:
				raise SchemaError(f"Override path does not exist: {'.'.join(parts[: index + 1])}")
			if not isinstance(next_target, dict):
				raise SchemaError(f"Override path is not an object: {path}")
			target = next_target
		target[parts[-1]] = value


def _is_yaml_value(value: Any) -> bool:
	if value is None or isinstance(value, (str, int, float, bool)):
		return True
	if isinstance(value, list):
		return all(_is_yaml_value(item) for item in value)
	if isinstance(value, dict):
		return all(isinstance(key, str) and _is_yaml_value(item) for key, item in value.items())
	return False

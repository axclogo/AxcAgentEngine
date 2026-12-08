"""Host-owned services and registry; models bind per Agent instance. 宿主持有服务与注册表；模型按 Agent 实例绑定。"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from sys import exception
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import yaml
from pydantic import ValidationError

from axc_agent_engine.extensions.agent import AgentDefinition, AgentResources, AgentScheduling
from axc_agent_engine.extensions.agent_ports import Agent, AgentLifecycle
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_validation import AgentConfigIssue
from axc_agent_engine.extensions.context import PluginContext, agent_info_from_runtime, model_info_from_models
from axc_agent_engine.extensions.errors import (
	ConfigError,
	ExecutionTimeoutError,
	HostActionRequiredError,
	InvalidArgumentError,
	MissingServiceError,
	NotFoundError,
	PluginInitError,
	SchemaError,
	StateConflictError,
)
from axc_agent_engine.extensions.events import Event
from axc_agent_engine.extensions.execution import ExecutionConfig, ExecutionContext, ExecutionServices
from axc_agent_engine.extensions.host import ConcurrencyConfig, HostServices
from axc_agent_engine.extensions.model_provider import LLMProvider
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.policy import CapabilityPolicyEvaluator
from axc_agent_engine.extensions.registry import PluginRegistryPort
from axc_agent_engine.extensions.resources import ResourceRegistry, ensure_resource_registry
from axc_agent_engine.extensions.run_context import dict_or_empty
from axc_agent_engine.extensions.run_request import RunCancellation, require_identifier, require_text
from axc_agent_engine.extensions.runtime_ports import ToolRegistryPort
from axc_agent_engine.extensions.runtime_services import (
	AGENT_FACTORY,
	AGENT_LOOKUP,
	SESSION_FACTORY,
	TOOL_REGISTRY_FACTORY,
)
from axc_agent_engine.extensions.schema import AgentConfig
from axc_agent_engine.extensions.tool_call import ToolCallOptions, ToolCallResult
from axc_agent_engine.extensions.tool_names import ToolNameMappingConfig
from axc_agent_engine.kernel import Kernel, Plugin, Scope, load_manifest
from axc_agent_engine.plugin_support.concurrency import ExecutionLimiter
from axc_agent_engine.plugins.runtime.agent_runtime.config_validation import strategy_configs, validate_agent_config
from axc_agent_engine.plugins.runtime.agent_runtime.input import PassthroughInputProvider
from axc_agent_engine.plugins.runtime.agent_runtime.loader import PluginCleanup, initialized_plugins
from axc_agent_engine.plugins.runtime.agent_runtime.plugin_manager import PluginManager
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
from axc_agent_engine.plugins.runtime.agent_runtime.runtime.manual import ManualToolExecution, execute_manual_tool
from axc_agent_engine.plugins.runtime.agent_runtime.runtime.run_control import RunControlRegistry

if TYPE_CHECKING:
	from axc_agent_engine.plugins.runtime.task_runtime.contracts import TaskRuntime


@dataclass(frozen=True)
class _StandaloneToolCall:
	plugin: str
	name: str
	arguments: dict
	config: dict
	workspace: str
	options: ToolCallOptions | None


class AgentConfigLoader:
	def load(self, yaml_path: str | Path) -> tuple[Path, AgentConfig, str]:
		if isinstance(yaml_path, str):
			require_text(yaml_path, "Agent YAML path")
		elif not isinstance(yaml_path, Path):
			raise InvalidArgumentError(f"Agent YAML path must be str or Path: {yaml_path!r}")
		path = Path(yaml_path)
		try:
			raw = yaml.safe_load(_read_template_text(path))
		except yaml.YAMLError as e:
			raise SchemaError(f"Agent YAML {path} 解析失败: {e}") from e
		try:
			config = AgentConfig(**raw)
		except (ValidationError, TypeError) as e:
			raise SchemaError(f"Agent YAML {path} 校验失败: {e}") from e
		return path, config, _system_prompt(config, path)


class Host:
	"""Agent 执行引擎。 Agent execution engine used by hosts to load, run, and unload agents."""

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
		self.events: asyncio.Queue[Event] = asyncio.Queue()
		self._config_loader = AgentConfigLoader()
		self._bind_host_ports(services)
		self._resources = ensure_resource_registry(resources)
		self._run_control = RunControlRegistry()
		self._concurrency = concurrency or ConcurrencyConfig()
		self._plugin_registry = PluginRegistry() if plugin_registry is None else plugin_registry
		self._engine_limiter = ExecutionLimiter(
			self._concurrency.max_concurrent_runs or 0,
			self._concurrency.queue_timeout or 0,
			name="engine",
		)
		self._execution_services = ExecutionServices(
			event_queue=self.events,
			artifact_store=services.artifact_store,
			message_bus=services.message_bus,
			audit_sink=services.audit_sink,
			checkpoint_store=services.checkpoint_store,
			command_executor=services.command_executor,
			policy_evaluator=services.policy_evaluator,
			run_control=self._run_control,
		)
		self._agents: dict[str, AgentLifecycle] = {}
		self._closed = False
		self._close_task: asyncio.Task | None = None
		self._pending_plugin_closes: set[PluginCleanup] = set()
		self._pending_scopes: set[Scope] = set()
		self._standalone_calls: set[asyncio.Task] = set()
		self._standalone_cleanups: set[asyncio.Task] = set()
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
		scope.provide(AGENT_LOOKUP, self.find_agent)
		scope.before_close(self._finish_plugin_closes)
		scope.before_close(self._close_standalone_calls)
		scope.defer(self._close_resources)

	def _bind_host_ports(self, services: HostServices) -> None:
		self._kv_store = services.kv_store
		self._message_persistence = services.message_store
		self._span_store = services.span_store
		self._message_bus = services.message_bus
		self._artifact_store = services.artifact_store
		self._input_provider = (
			PassthroughInputProvider() if services.input_provider is None else services.input_provider
		)

	@property
	def capabilities(self) -> Scope:
		"""Explicit service access for host extensions. 宿主扩展的显式服务入口。"""
		return self._kernel.scope

	@property
	def resources(self) -> ResourceRegistry:
		"""Resources shared with plugins. 注入插件的共享资源。"""
		return self._resources

	def validate_agent_config(self, config: dict[str, Any]) -> list[AgentConfigIssue]:
		"""Validate schema and selection without I/O or instantiation. 校验结构及策略选择，不读取文件或构造实例。"""
		return validate_agent_config(config, self._plugin_registry)

	def load_agent_template(self, yaml_path: str | Path) -> AgentTemplate:
		"""Load Agent YAML as a reusable template without binding models or plugins. 加载 Agent YAML 为可复用模板，不绑定模型或插件。"""
		path, config, system_prompt = self._config_loader.load(yaml_path)
		return AgentTemplate(self, path, config, system_prompt)

	def _instantiate_agent(
		self,
		template: AgentTemplate,
		models: AgentModels,
		mounts: dict[str, object] | ResourceRegistry | None = None,
		metadata: dict[str, Any] | None = None,
		overrides: dict[str, Any] | None = None,
	) -> Agent:
		if metadata is not None and not isinstance(metadata, dict):
			raise InvalidArgumentError("Template metadata must be dictionaries")
		config, system_prompt = template._materialize(overrides)
		if self._closed:
			raise StateConflictError("Host is closed")
		if config.name in self._agents:
			raise StateConflictError(f"Agent is already loaded: {config.name}; unload it before replacement")
		plugins_raw = strategy_configs(config)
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
			scheduling=AgentScheduling(engine_limiter=self._engine_limiter),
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
			agent_getter=self.find_agent,
			agent_lister=self.list_agents,
			model_info=model_info_from_models(models.default, models.fallback, models.utility_or_default),
			agent_info=agent_info_from_runtime(
				name=config.name,
				description=config.description,
				workspace=config.runtime.workspace,
				strategy=config.runtime.strategy,
			),
		)

	def get_agent(self, name: str) -> Agent:
		"""Return the loaded Agent; missing names raise NotFoundError. 返回已加载 Agent；名称不存在时抛 NotFoundError。"""
		agent = self.find_agent(name)
		if agent is None:
			raise NotFoundError(f"Agent is not loaded: {name}")
		return agent

	def find_agent(self, name: str) -> Agent | None:
		"""Look up a loaded Agent without mutation. 查询已加载 Agent，不存在时返回 None，不修改状态。"""
		require_identifier(name, "agent name")
		return self._agents.get(name)

	def list_agents(self) -> list[Agent]:
		return list(self._agents.values())

	async def delete_session(self, name: str, session_id: str) -> None:
		"""Delete one Agent session through its public lifecycle, loaded or not. 通过公开生命周期删除单个 Agent 会话。"""
		require_identifier(name, "agent name")
		require_identifier(session_id, "session_id")
		agent = self.find_agent(name)
		if agent is not None:
			await agent.reset_session(session_id)
			return
		manager = self._kernel.require(SESSION_FACTORY)(name, persistence=self._message_persistence)
		await manager.remove(session_id)

	async def call_tool(
		self,
		plugin: str,
		name: str,
		arguments: dict,
		*,
		config: dict,
		workspace: str,
		options: ToolCallOptions | None = None,
	) -> ToolCallResult:
		"""Invoke one standalone tool without constructing an Agent. 不构造 Agent，调用一个 standalone 工具。"""
		if self._closed:
			raise StateConflictError("Host is closed")
		require_identifier(plugin, "plugin")
		require_identifier(name, "tool name")
		require_text(workspace, "workspace")
		if not isinstance(config, dict):
			raise InvalidArgumentError("config must be a dictionary")
		options = ToolCallOptions() if options is None else options
		if not isinstance(options, ToolCallOptions):
			raise InvalidArgumentError("options must be ToolCallOptions or None")
		if options.run_id is None:
			options = replace(options, run_id=uuid4().hex)
		self._require_standalone_tool(plugin, name)
		call = _StandaloneToolCall(plugin, name, arguments, self._standalone_config(config), workspace, options)
		task = asyncio.create_task(self._call_standalone(call))
		self._standalone_calls.add(task)
		task.add_done_callback(self._standalone_calls.discard)
		return await task

	def _require_standalone_tool(self, plugin: str, name: str) -> None:
		declaration = self._plugin_registry.get_plugin_declaration(plugin)
		tool = next((item for item in declaration.tools if item.name == name), None)
		if tool is None:
			raise NotFoundError(f"Plugin {plugin!r} does not declare tool {name!r}")
		if tool.invocation != "standalone":
			raise InvalidArgumentError(f"Tool {plugin}.{name} requires an Agent")
		if declaration.depends_on:
			raise InvalidArgumentError(f"Standalone plugin {plugin} declares hard plugin dependencies")

	@staticmethod
	def _standalone_config(config: dict) -> dict:
		if "enabled" in config and config["enabled"] is not True:
			raise ConfigError("Standalone tool calls require an enabled plugin configuration")
		return {"enabled": True, **config}

	@asynccontextmanager
	async def _standalone_slot(self, _session_id):
		async with self._engine_limiter.slot():
			if self._closed:
				raise StateConflictError("Host is closed")
			yield

	async def _call_standalone(self, call: _StandaloneToolCall) -> ToolCallResult:
		registry, scope, plugin_ctx, ctx = self._standalone_context(call.workspace)
		pending: set[PluginCleanup] = set()
		configs = {call.plugin: call.config}
		if call.plugin != "human_in_the_loop" and "human_in_the_loop" in self._plugin_registry:
			configs["human_in_the_loop"] = {"enabled": True}
		try:
			with initialized_plugins(configs, plugin_ctx, self._plugin_registry, pending) as active:
				pending.add(PluginCleanup(active, schedule=False))
				manager = PluginManager(active)
				for plugin in manager.plugins:
					tools = plugin.get_tools()
					plugin.validate_tools(tools)
					registry.register_many(tools, plugin_name=plugin.name)
				registry.freeze()
				execution = ManualToolExecution(
					registry,
					manager,
					ctx,
					call.options,
					self._run_control,
					self._standalone_slot,
				)
				return await execute_manual_tool(call.name, call.arguments, execution)
		finally:
			original = exception()
			run_id = call.options.run_id if call.options is not None else None
			token = self._run_control.token(run_id) if run_id is not None else None
			if token is not None and any(not task.done() for task in token.tasks):
				assert run_id is not None
				cleanup = asyncio.create_task(self._close_standalone_after_run(pending, registry, scope, run_id))
				self._standalone_cleanups.add(cleanup)
				cleanup.add_done_callback(self._standalone_cleanup_finished)
			else:
				errors = await self._close_standalone(pending, registry, scope)
				if errors:
					group = [original, *errors] if original is not None else errors
					raise BaseExceptionGroup("Standalone tool cleanup failed", group) from None

	def _standalone_context(self, workspace: str) -> tuple[ToolRegistryPort, Scope, PluginContext, ExecutionContext]:
		registry = self._kernel.require(TOOL_REGISTRY_FACTORY)()
		scope = self._kernel.scope.child()
		plugin_ctx = PluginContext(
			tool_registry=registry,
			kv_store=self._kv_store,
			message_persistence=self._message_persistence,
			span_store=self._span_store,
			message_bus=self._message_bus,
			artifact_store=self._artifact_store,
			resources=self._resources,
			capabilities=scope,
			workspace=workspace,
			agent_info=agent_info_from_runtime(workspace=workspace),
		)
		services = replace(self._execution_services, capabilities=scope)
		if services.policy_evaluator is None:
			services = replace(services, policy_evaluator=CapabilityPolicyEvaluator())
		config = ExecutionConfig(workspace=workspace, human_in_the_loop=True, parallel_tool_calls=False)
		ctx = ExecutionContext(config=config, services=services)
		ctx.runtime.agent_info = plugin_ctx.agent_info
		ctx.runtime.model_info = plugin_ctx.model_info
		return registry, scope, plugin_ctx, ctx

	def _standalone_cleanup_finished(self, task: asyncio.Task) -> None:
		error = None if task.cancelled() else task.exception()
		if error is None:
			self._standalone_cleanups.discard(task)

	async def _close_standalone_after_run(
		self, pending: set[PluginCleanup], registry: ToolRegistryPort, scope: Scope, run_id: str
	) -> None:
		token = self._run_control.token(run_id)
		tasks = tuple(token.tasks) if token is not None else ()
		if tasks:
			await asyncio.gather(*tasks, return_exceptions=True)
		errors = await self._close_standalone(pending, registry, scope)
		if errors:
			raise BaseExceptionGroup("Standalone tool cleanup failed", errors)

	@staticmethod
	async def _close_standalone(
		pending: set[PluginCleanup], registry: ToolRegistryPort, scope: Scope
	) -> list[BaseException]:
		errors: list[BaseException] = []
		results = await asyncio.gather(*(cleanup.finish() for cleanup in tuple(pending)), return_exceptions=True)
		errors.extend(result for result in results if isinstance(result, BaseException))
		try:
			registry.close()
		except (RuntimeError, ValueError, TypeError) as exc:
			errors.append(exc)
		result = await asyncio.gather(scope.close(), return_exceptions=True)
		errors.extend(item for item in result if isinstance(item, BaseException))
		return errors

	def is_run_active(self, run_id: str) -> bool:
		"""Include queued runs until cleanup finishes. 从排队占用到清理完成均视为活动运行。"""
		require_identifier(run_id, "run_id")
		return self._run_control.is_active(run_id)

	def cancel_run(self, run_id: str, *, reason: str) -> RunCancellation:
		"""Request cancellation; missing runs raise NotFoundError. 请求取消；运行不存在时抛 NotFoundError。"""
		require_identifier(run_id, "run_id")
		require_text(reason, "reason")
		token = self._run_control.token(run_id)
		if token is None:
			raise NotFoundError(f"Run is not active: {run_id}")
		already_cancelled = token.cancelled
		token.cancel(reason)
		return RunCancellation(run_id, reason, already_cancelled)

	async def unload_agent(self, name: str) -> None:
		"""Close and remove an Agent; missing names raise NotFoundError. 关闭并移除 Agent；名称不存在时抛 NotFoundError。"""
		agent = self.get_agent(name)
		await agent.close()
		if self._agents.get(name) is agent:
			self._agents.pop(name)

	@property
	def tasks(self) -> TaskRuntime:
		"""Require task_runtime without transferring ownership. 获取 task_runtime，不转移资源所有权。"""
		from axc_agent_engine.plugins.runtime.task_runtime.contracts import TASKS

		try:
			return self.capabilities.require(TASKS)
		except LookupError as exc:
			raise MissingServiceError("Host.tasks requires the task_runtime plugin") from exc

	async def close(self) -> None:
		"""Stop task workers, close agents and await pending rollback. 停止任务执行、关闭 Agent 并等待回滚。"""
		self._stop_admission()
		if self._close_task is None or self._close_task.done() and self._close_task.exception() is not None:
			self._close_task = asyncio.create_task(self._kernel.close())
		await asyncio.shield(self._close_task)

	def _stop_admission(self) -> None:
		if asyncio.current_task() in self._standalone_calls:
			raise StateConflictError("An active standalone tool call cannot close its own Host")
		for agent in self._agents.values():
			agent._check_shutdown()
		for agent in self._agents.values():
			agent._stop_admission()
		self._closed = True

	async def _close_resources(self) -> None:
		self._stop_admission()
		await self._close_standalone_calls()
		operations = [self.unload_agent(name) for name in tuple(self._agents)]
		operations.append(self._finish_plugin_closes())
		results = await asyncio.gather(*operations, return_exceptions=True)
		errors = [error for error in results if isinstance(error, BaseException)]
		if errors:
			raise BaseExceptionGroup("Engine cleanup failed", errors)

	async def _close_standalone_calls(self) -> None:
		tasks = tuple(self._standalone_calls)
		for task in tasks:
			task.cancel()
		if tasks:
			try:
				results = await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 5)
			except TimeoutError as exc:
				raise ExecutionTimeoutError("Standalone tool calls did not stop within 5 seconds") from exc
			errors = [
				result
				for result in results
				if isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError)
			]
			if errors:
				raise BaseExceptionGroup("Standalone tool cleanup failed", errors)
		try:
			await asyncio.wait_for(self._run_control.close(), 5)
		except TimeoutError as exc:
			raise ExecutionTimeoutError("Registered runs did not stop within 5 seconds") from exc
		cleanups = tuple(self._standalone_cleanups)
		if cleanups:
			try:
				results = await asyncio.wait_for(asyncio.gather(*cleanups, return_exceptions=True), 5)
			except TimeoutError as exc:
				raise ExecutionTimeoutError("Standalone tool cleanup did not finish within 5 seconds") from exc
			errors = [
				result
				for result in results
				if isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError)
			]
			if errors:
				raise BaseExceptionGroup("Standalone tool cleanup failed", errors)
			self._standalone_cleanups.difference_update(cleanups)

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
	"""Reusable YAML template; bind plugins and models on instantiation. 可复用 YAML 模板；实例化时绑定插件与模型。"""

	def __init__(self, engine: Host, path: Path, config: AgentConfig, system_prompt: str) -> None:
		self._engine = engine
		self.path = path
		self.config = config
		self.system_prompt = system_prompt

	async def instantiate(
		self,
		*,
		models: AgentModels,
		mounts: dict[str, object] | ResourceRegistry | None = None,
		metadata: dict[str, Any] | None = None,
		overrides: dict[str, Any] | None = None,
	) -> Agent:
		"""Finish pending rollback before a failed bind returns. 绑定失败时等待异步回滚完成。"""
		complete = False
		try:
			agent = self._engine._instantiate_agent(
				self, models=models, mounts=mounts, metadata=metadata, overrides=overrides
			)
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
		raw["plugins"] = {name: config.model_dump(exclude_unset=True) for name, config in self.config.plugins.items()}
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
	return _read_template_text(prompt_path)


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


def _read_template_text(path: Path) -> str:
	"""Read UTF-8 configuration with explicit resource failures. 读取 UTF-8 配置并明确区分资源故障。"""
	try:
		return path.read_text(encoding="utf-8")
	except FileNotFoundError as exc:
		raise NotFoundError(f"Agent configuration file not found: {path}") from exc
	except IsADirectoryError as exc:
		raise InvalidArgumentError(f"Agent configuration path must be a file: {path}") from exc
	except UnicodeDecodeError as exc:
		raise ConfigError(f"Agent configuration file must be UTF-8: {path}") from exc
	except OSError as exc:
		raise HostActionRequiredError(f"Cannot read Agent configuration {path}: {exc}") from exc

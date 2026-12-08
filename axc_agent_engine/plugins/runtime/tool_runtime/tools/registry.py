"""Per-agent tool registry. 工具注册表 — Agent 级"""

import threading
import time
from typing import Any

from axc_agent_engine.extensions.errors import SchemaError
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_names import ToolNameMappingConfig, ToolNameMappingError
from axc_agent_engine.plugins.runtime.tool_runtime.tools.name_mapping import ToolNameMapper
from axc_agent_engine.plugins.runtime.tool_runtime.tools.validation import ToolArgumentValidator


class ToolRegistrationResolver:
	"""Normalizes tool registration input and model-facing names. 规范化工具注册输入和模型可见名称。"""

	def __init__(self, name_mapping: ToolNameMappingConfig | ToolNameMapper | None = None) -> None:
		self._name_mapper = name_mapping if isinstance(name_mapping, ToolNameMapper) else ToolNameMapper(name_mapping)

	def normalize(self, tool: ToolDefinition) -> ToolDefinition:
		if not isinstance(tool, ToolDefinition):
			raise TypeError("ToolRegistry only accepts ToolDefinition instances")
		if not isinstance(tool.name, str) or not tool.name.strip():
			raise SchemaError("Tool must declare a non-empty name")
		if not isinstance(tool.display_name, str) or not tool.display_name.strip():
			raise ValueError(f"Tool {tool.name!r} must declare a non-empty display_name")
		ToolArgumentValidator.validate_schema(tool.parameters)
		return tool

	def resolve_name(self, name: str) -> str:
		return self._name_mapper.decode(name)

	def model_name(self, name: str) -> str:
		return self._name_mapper.encode(name)

	def clear(self) -> None:
		self._name_mapper.clear()


class ToolSchemaPresenter:
	"""Builds provider-facing tool schemas from internal definitions. 从内部定义生成模型供应方使用的工具参数结构。"""

	def __init__(self, resolver: ToolRegistrationResolver) -> None:
		self._resolver = resolver

	def openai_schemas(self, tools: dict[str, ToolDefinition]) -> list[dict[str, Any]]:
		schemas = []
		for tool in sorted(tools.values(), key=lambda t: t.name):
			if tool.deferred:
				continue
			schema = tool.to_openai_schema()
			schema["function"]["name"] = self._resolver.model_name(tool.name)
			schemas.append(schema)
		return schemas


class ToolRegistry:
	"""Agent 级工具注册表。"""

	def __init__(self, name_mapping: ToolNameMappingConfig | ToolNameMapper | None = None) -> None:
		self._tools: dict[str, ToolDefinition] = {}
		self._parent: ToolRegistry | None = None
		self._read_only = False
		self._reserved_write = ""
		self._closed = False
		self._resolver = ToolRegistrationResolver(name_mapping)
		self._schema_presenter = ToolSchemaPresenter(self._resolver)
		# Registry initialization uses a synchronous lock. 中文：这里刻意使用 threading.Lock：注册只发生在初始化阶段，不在 async 上下文中，
		# This avoids blocking the event loop. 因此不会阻塞事件循环。
		self._lock = threading.Lock()
		self._frozen = False
		self._schema_version = 0
		self._registration_log: list[dict[str, Any]] = []

	def freeze(self) -> None:
		"""Freeze registration while permitting explicit late registration. 初始化后锁定注册表；仍允许通过 register_late() 后注册。"""
		self._frozen = True

	def register(self, tool: ToolDefinition, plugin_name: str = "") -> None:
		"""Register a tool with its owning plugin. 注册工具并记录所属插件。"""
		if self._frozen:
			raise RuntimeError("ToolRegistry is frozen, cannot register tools")
		self._do_register(tool, source=plugin_name or "initial")

	def register_late(
		self,
		tool: ToolDefinition,
		plugin_name: str = "",
		reason: str = "late_registration",
	) -> None:
		"""Register late tools with provenance and a new schema version. 后注册工具并记录来源、更新 schema 版本。"""
		self._do_register(tool, source=plugin_name or "unknown", reason=reason)

	def register_late_many(
		self,
		tools: list[ToolDefinition],
		plugin_name: str = "",
		reason: str = "late_registration",
	) -> None:
		"""Register a batch atomically after the initial phase. 初始化后原子批量注册。"""
		self._register_batch(tools, plugin_name or "unknown", reason, late=True)

	def _do_register(
		self,
		tool: ToolDefinition,
		source: str = "initial",
		reason: str = "register",
	) -> None:
		"""Internal tool registration. 内部注册逻辑。"""
		tool = self._resolver.normalize(tool)
		with self._lock:
			self._do_register_locked(tool, source, reason)

	def _do_register_locked(self, tool: ToolDefinition, source: str, reason: str) -> None:
		if self._is_closed():
			raise RuntimeError("Tool registry is closed")
		if self._read_only and (
			(tool.name == self._reserved_write and tool.name in self._tools)
			or (not tool.is_read_only and tool.name != self._reserved_write)
		):
			raise ValueError("A read-only overlay only accepts reads and its reserved operation")
		if tool.name in self._visible_tools():
			raise ValueError(f"Duplicate tool name: {tool.name}")
		self._resolver.model_name(tool.name)
		self._tools[tool.name] = tool
		self._schema_version += 1
		self._registration_log.append(
			{
				"name": tool.name,
				"source": source,
				"reason": reason,
				"version": self._schema_version,
				"timestamp": time.time(),
				"frozen": self._frozen,
			}
		)

	def register_many(self, tools: list[ToolDefinition], plugin_name: str = "") -> None:
		"""Register tools atomically with their owning plugin. 原子批量注册工具并记录所属插件。"""
		self._register_batch(tools, plugin_name or "initial", "register", late=False)

	def _register_batch(self, tools: list[ToolDefinition], source: str, reason: str, *, late: bool) -> None:
		if self._frozen and not late:
			raise RuntimeError("ToolRegistry is frozen, cannot register tools")
		normalized = [self._resolver.normalize(tool) for tool in tools]
		names = [tool.name for tool in normalized]
		if len(names) != len(set(names)):
			raise ValueError("Duplicate tool name in registration batch")
		mapper = self._resolver._name_mapper
		with self._lock:
			mapping = mapper.snapshot()
			registered = dict(self._tools)
			version = self._schema_version
			log = list(self._registration_log)
			try:
				for tool in normalized:
					self._do_register_locked(tool, source, reason)
			except (ValueError, TypeError, RuntimeError, SchemaError, ToolNameMappingError):
				self._tools = registered
				self._schema_version = version
				self._registration_log = log
				mapper.restore(mapping)
				raise

	def get(self, name: str) -> ToolDefinition | None:
		return self._visible_tools().get(self.resolve_name(name))

	def resolve_name(self, name: str) -> str:
		"""Resolve a model-facing alias back to the internal tool name. 将模型可用的别名还原为内部工具名。"""
		return self._resolver.resolve_name(name)

	def model_name(self, name: str) -> str:
		"""Return the model-facing alias for an internal tool name. 从内部工具名获取模型可用的别名。"""
		return self._resolver.model_name(name)

	def for_run(self, tools: list[ToolDefinition]) -> "ToolRegistry":
		"""Isolate task-bound tools from other concurrent sessions. 将任务绑定工具与其他并发会话隔离。"""
		if self._is_closed():
			raise RuntimeError("Tool registry is closed")
		registry = ToolRegistry()
		registry._resolver = self._resolver
		registry._schema_presenter = ToolSchemaPresenter(self._resolver)
		registry._parent = self
		for tool in tools:
			if registry.has(tool.name):
				raise ValueError(f"Reserved task tool already registered: {tool.name}")
			registry.register(tool)
		registry.freeze()
		return registry

	def read_only_overlay(self, tool: ToolDefinition) -> "ToolRegistry":
		if self._is_closed():
			raise RuntimeError("Tool registry is closed")
		registry = ToolRegistry()
		registry._resolver = self._resolver
		registry._schema_presenter = ToolSchemaPresenter(self._resolver)
		registry._parent = self
		registry._read_only = True
		registry._reserved_write = tool.name
		registry.register(tool)
		registry.freeze()
		return registry

	def get_all(self) -> list[ToolDefinition]:
		return list(self._visible_tools().values())

	def get_openai_schemas(self) -> list[dict[str, Any]]:
		"""Return name-sorted schemas, excluding deferred tools. 返回按名称排序的工具 schema，排除延迟注入工具。"""
		return self._schema_presenter.openai_schemas(self._visible_tools())

	def has(self, name: str) -> bool:
		return name in self._visible_tools()

	def clear(self) -> None:
		with self._lock:
			self._tools.clear()
			if self._parent is None:
				self._resolver.clear()
			self._schema_version = 0
			self._registration_log.clear()

	def close(self) -> None:
		"""Revoke tools and reject later registration. 撤销工具并拒绝后续注册。"""
		if self._closed:
			return
		self.clear()
		self._parent = None
		self._closed = True

	@property
	def count(self) -> int:
		return len(self._visible_tools())

	@property
	def schema_version(self) -> int:
		return self._schema_version + (self._parent.schema_version if self._parent else 0)

	def registration_log(self) -> list[dict[str, Any]]:
		return (self._parent.registration_log() if self._parent else []) + [
			dict(item) for item in self._registration_log
		]

	def _is_closed(self) -> bool:
		return self._closed or (self._parent is not None and self._parent._is_closed())

	def _visible_tools(self) -> dict[str, ToolDefinition]:
		if self._is_closed():
			return {}
		if self._parent is None:
			return self._tools
		inherited = self._parent._visible_tools()
		if self._read_only:
			inherited = {name: tool for name, tool in inherited.items() if tool.is_read_only}
		if collision := inherited.keys() & self._tools.keys():
			raise ValueError(f"Reserved task tools were registered by a plugin: {sorted(collision)}")
		return {**inherited, **self._tools}

"""Base class for all builtin and external plugins. 插件基类 — 所有内置和外部插件都继承它。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Generic, TypeVar, cast

from axc_agent_engine.extensions.config_schema import PluginConfigSchema, normalize_plugin_config_schema
from axc_agent_engine.extensions.declarations import (
	CapabilityDeclaration,
	ConfigAvailability,
	PluginCategory,
	PluginDeclaration,
	ResourceAvailability,
	ToolDeclaration,
)
from axc_agent_engine.extensions.errors import PluginInitError
from axc_agent_engine.kernel import PluginManifest, ServiceKey, resolve_interfaces

if TYPE_CHECKING:
	from axc_agent_engine.extensions.context import PluginContext
	from axc_agent_engine.extensions.execution import ExecutionContext
	from axc_agent_engine.extensions.schema import ToolDefinition
	from axc_agent_engine.extensions.tool_output import ToolOutput


@dataclass(frozen=True)
class PreToolCallDecision:
	"""A single tool call’s gate result. 单次工具调用的放行或拒绝结果。"""

	allowed: bool
	arguments: dict
	plugin_name: str = ""
	reason: str = ""
	code: str = "tool.rejected_by_plugin"
	details: dict | None = None


_ManifestValue = TypeVar("_ManifestValue")


class _ManifestAttribute(Generic[_ManifestValue]):
	"""Read-only views over the single manifest source. 单一清单来源的只读视图。"""

	def __init__(self, field: str) -> None:
		self._field = field

	def __get__(self, instance: BasePlugin | None, owner: type[BasePlugin]) -> _ManifestValue:
		source = owner if instance is None else instance
		return cast(_ManifestValue, getattr(source.manifest, self._field))

	def __set__(self, instance: BasePlugin, value: object) -> None:
		raise AttributeError("Plugin metadata is declared only in its immutable manifest")


class BasePlugin:
	"""Plugin lifecycle and async hook contract. 插件生命周期及异步 hook 契约。"""

	manifest: ClassVar[PluginManifest]
	name = _ManifestAttribute[str]("id")
	display_name = _ManifestAttribute[str]("name")
	display_name_en = _ManifestAttribute[str]("name_en")
	description = _ManifestAttribute[str]("description")
	description_en = _ManifestAttribute[str]("description_en")
	supports_session_fork: bool = True
	priority: int = 50
	phase: str = "core"  # English: execution ordering phase, "pre" | "core" | "post". 中文：用于排序的执行阶段。
	version = _ManifestAttribute[str]("version")
	depends_on = _ManifestAttribute[tuple[str, ...]]("dependencies")
	services: ClassVar[tuple[ServiceKey, ...]] = ()
	category: ClassVar[PluginCategory]
	config_schema: PluginConfigSchema | dict | None = None
	tool_declarations: ClassVar[tuple[ToolDeclaration, ...]] = ()
	capability_declarations: ClassVar[tuple[CapabilityDeclaration, ...]] = ()
	required_resources: ClassVar[tuple[str, ...]] = ()
	optional_resources: ClassVar[tuple[str, ...]] = ()
	_declaration_config: dict | None = None
	_declared_tools: tuple[ToolDeclaration, ...] | None = None
	host_operations: ClassVar[tuple[str, ...]] = ()
	exclusive_host_operations: ClassVar[tuple[str, ...]] = ()
	dynamic_tools: ClassVar[bool] = False
	requires_persisted_scope: ClassVar[bool] = False

	def __init_subclass__(cls) -> None:
		super().__init_subclass__()
		legacy = {
			"name",
			"display_name",
			"display_name_en",
			"description",
			"description_en",
			"version",
			"depends_on",
			"required_services",
		} & cls.__dict__.keys()
		if legacy:
			raise TypeError(f"Plugin metadata must use manifest; duplicate fields: {sorted(legacy)}")

	@classmethod
	def tool_declarations_for(cls, config: dict) -> tuple[ToolDeclaration, ...]:
		return cls.tool_declarations

	@classmethod
	def optional_resources_for(cls, config: dict) -> tuple[str, ...]:
		return cls.optional_resources

	@classmethod
	def declaration_for(cls, config: dict | None = None) -> PluginDeclaration:
		settings = config or {}
		declaration = PluginDeclaration(
			name=cls.name,
			display_name=cls.display_name,
			display_name_en=cls.display_name_en,
			description=cls.description,
			description_en=cls.description_en,
			category=cls.category,
			required_services=cls.manifest.requires,
			required_resources=cls.required_resources,
			optional_resources=cls.optional_resources_for(settings),
			tools=cls.tool_declarations_for(settings),
			capabilities=cls.capability_declarations,
			depends_on=tuple(cls.depends_on),
			dynamic_tools=cls.dynamic_tools,
			host_operations=cls.host_operations,
			exclusive_host_operations=cls.exclusive_host_operations,
		)
		schema = normalize_plugin_config_schema(cls.config_schema)
		fields = {field.key for field in schema.fields}
		resources = set(declaration.required_resources) | set(declaration.optional_resources)
		for tool in declaration.tools:
			if isinstance(tool.availability, ConfigAvailability) and tool.availability.key not in fields:
				raise PluginInitError(
					f"Tool {tool.name} availability references unknown config key {tool.availability.key}"
				)
			if isinstance(tool.availability, ResourceAvailability) and tool.availability.resource not in resources:
				raise PluginInitError(
					f"Tool {tool.name} availability references undeclared resource {tool.availability.resource}"
				)
		return declaration

	def _set_declaration_context(self, config: dict) -> None:
		self._declaration_config = config
		self._declared_tools = self.tool_declarations_for(config)
		self.declaration_for(config)

	def get_tool_declarations(self) -> tuple[ToolDeclaration, ...]:
		if self._declared_tools is not None:
			return self._declared_tools
		return self.tool_declarations_for(self._declaration_config or {})

	def _availability_matches(self, availability: ConfigAvailability | ResourceAvailability | None) -> bool:
		if availability is None:
			return True
		if isinstance(availability, ResourceAvailability):
			resource = self._plugin_ctx.resources.get(availability.resource)
			if resource is None:
				return False
			return not availability.attribute or callable(getattr(resource, availability.attribute, None))
		value = self._config_value(availability.key)
		if availability.operator == "eq":
			return value == availability.value
		if availability.operator == "ne":
			return value != availability.value
		if availability.operator == "non_empty":
			return bool(value)
		return not value

	def _config_value(self, key: str) -> object:
		config = self._declaration_config or {}
		if key in config:
			return config[key]
		schema = normalize_plugin_config_schema(self.config_schema)
		return next((field.default for field in schema.fields if field.key == key), None)

	def available_tool_declarations(self) -> tuple[ToolDeclaration, ...]:
		return tuple(item for item in self.get_tool_declarations() if self._availability_matches(item.availability))

	def _tool_definition(self, name: str, execution):
		from axc_agent_engine.extensions.schema import ToolDefinition

		declaration = next(item for item in self.get_tool_declarations() if item.name == name)
		return ToolDefinition.from_declaration(declaration, execution)

	def validate_tools(self, tools: list[ToolDefinition]) -> None:
		expected = {item.name: item for item in self.available_tool_declarations()}
		actual = {tool.name: tool for tool in tools}
		if len(actual) != len(tools):
			raise PluginInitError(f"Plugin {self.name} returned duplicate tools")
		missing = {name for name, item in expected.items() if not item.loadable} - actual.keys()
		unexpected = actual.keys() - expected.keys()
		if missing or (unexpected and not self.dynamic_tools):
			raise PluginInitError(
				f"Plugin {self.name} tools do not match declarations: "
				f"missing={sorted(missing)}, unexpected={sorted(unexpected)}"
			)
		for name, tool in actual.items():
			declaration = expected.get(name)
			if declaration is None and self.dynamic_tools:
				if tool.declaration is None:
					raise PluginInitError(f"Dynamic tool {name} must carry a declaration")
				continue
			if tool.declaration != declaration:
				raise PluginInitError(f"Plugin {self.name} tool {name} does not match its declaration")

	def initialize(self, config: dict, plugin_ctx: PluginContext) -> None:
		"""Store config and context; subclasses must call super(). 保存配置与上下文；子类必须调用父类初始化。"""
		self._plugin_ctx = plugin_ctx

	async def call_host_operation(self, name: str, ctx: ExecutionContext) -> object:
		raise ValueError(f"Plugin {self.name} does not implement host operation {name}")

	def capture_session(self, ctx: ExecutionContext) -> dict | None:
		"""Portable session-private data at this cut. 此切点上的可移植会话私有数据。"""
		return None

	async def restore_session(self, ctx: ExecutionContext, state: dict) -> None:
		"""Install a detached seed in the child session. 将独立的起始数据还原至子会话。"""
		raise ValueError(f"Plugin {self.name} cannot restore session data")

	def fork_scope(self, scope: str | None, source: dict, target: dict, state: dict | None) -> str | None:
		"""Bind a stored scope to the child identity. 将已存作用域绑定到子会话身份。"""
		if scope is not None:
			raise ValueError(f"Plugin {self.name} cannot fork its stored scope")
		return None

	async def close(self) -> None:
		"""Release plugin resources asynchronously. 释放插件资源（异步）。"""

	# Asynchronous lifecycle hooks. 异步生命周期钩子。

	async def on_session_reset(self, agent_name: str, session_id: str) -> None:
		"""Drop session state. An empty ID covers all sessions of this agent. 清理会话状态，空 ID 表示当前 Agent 的全部会话。"""

	async def on_session_rewind(self, agent_name: str, session_id: str, before_run_id: str) -> None:
		"""Run before history is rewritten. 在历史改写前调用。"""

	async def on_execution_start(self, exec_ctx: ExecutionContext) -> None:
		pass

	async def on_execution_end(self, exec_ctx: ExecutionContext, result: str, error: str) -> None:
		pass

	async def on_execution_complete(self, exec_ctx: ExecutionContext, result: str, trace: dict) -> str:
		"""Post-process the final result after execution completes. 执行完成后的处理，可修改最终结果。"""
		return result

	async def on_round_end(
		self, exec_ctx: ExecutionContext, user_message: str, assistant_message: str, tool_calls: list[dict]
	) -> None:
		pass

	async def on_error(self, exec_ctx: ExecutionContext, error: Exception) -> None:
		pass

	async def on_plan_created(self, exec_ctx: ExecutionContext, plan_info: dict) -> None:
		"""Called when a plan is created. 计划创建后触发。"""

	async def on_step_completed(self, exec_ctx: ExecutionContext, step_info: dict) -> None:
		"""Called after a plan step completes. 步骤完成后触发。"""

	async def post_llm_call(
		self, exec_ctx: ExecutionContext, messages: list[dict], response: dict, duration_ms: int
	) -> None:
		pass

	async def pre_tool_call(
		self, exec_ctx: ExecutionContext, tool_name: str, arguments: dict
	) -> tuple[bool, dict] | PreToolCallDecision:
		"""Return permission and arguments, optionally with a rejection reason. 返回放行标志、参数及可选拒绝原因。"""
		return True, arguments

	async def post_tool_call(
		self, exec_ctx: ExecutionContext, tool_name: str, arguments: dict, result: ToolOutput, duration_ms: int
	) -> ToolOutput:
		"""Post-tool hook that receives and returns a ToolOutput. 工具调用后 hook，接收并返回 ToolOutput。"""
		return result

	async def on_tool_call_failed(
		self, exec_ctx: ExecutionContext, tool_name: str, arguments: dict, error: dict, duration_ms: int
	) -> None:
		"""Observe tool failures without changing results. 观察工具调用失败，不修改结果。"""

	# Synchronous hooks. 中文：── 同步 hooks（轻量，不做 I/O） ──
	# Lightweight synchronous hooks; do not perform I/O here. 同步钩子应轻量，避免在此执行 I/O。

	def inject_context(self, exec_ctx: ExecutionContext, topic: str = "") -> str:
		"""Return extra context to inject into the system prompt. 返回要注入 system prompt 的额外上下文。"""
		return ""

	async def transform_messages(
		self, messages: list[dict], exec_ctx: ExecutionContext, current_message: str = ""
	) -> list[dict]:
		"""LLM 调用前转换消息列表。"""
		return messages

	def get_tools(self) -> list[ToolDefinition]:
		"""Return tools using the initialized plugin context. 使用已初始化的插件上下文返回工具定义。"""
		return []

	def pre_llm_call(
		self, exec_ctx: ExecutionContext, messages: list[dict], tools: list[dict] | None
	) -> tuple[list[dict], list[dict] | None]:
		"""LLM 调用前 hook，返回 (messages, tools)。"""
		return messages, tools

	def should_stop(self, exec_ctx: ExecutionContext) -> tuple[bool, str]:
		"""Return whether execution should stop and the reason. 检查是否应停止执行，返回 (should_stop, reason)。"""
		return False, ""


def validate_behavior_manifest(plugin: BasePlugin | type[BasePlugin]) -> PluginManifest:
	"""Validate both registry classes and directly supplied instances. 统一验证注册类和直接提供的实例。"""
	manifest = getattr(plugin, "manifest", None)
	if not isinstance(manifest, PluginManifest) or manifest.entrypoint != "behavior":
		raise PluginInitError("Plugin must declare a behavior manifest")
	if getattr(plugin, "category", None) not in ("strategy", "resource", "capability"):
		raise PluginInitError("Plugin must declare category as strategy, resource or capability")
	try:
		resolve_interfaces(manifest, plugin.services)
	except (TypeError, ValueError) as error:
		raise PluginInitError(f"Plugin {manifest.id} interfaces are invalid: {error}") from error
	return manifest

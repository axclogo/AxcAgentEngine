"""Static plugin metadata, independent of runtime resources. 不依赖运行资源的插件静态声明。"""

from copy import deepcopy
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Any, Literal

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from axc_agent_engine.extensions.errors import PluginInitError

DeclarationRisk = Literal["safe", "moderate", "dangerous"]
PluginCategory = Literal["strategy", "resource", "capability"]
ToolInvocation = Literal["agent", "standalone"]
AvailabilityOperator = Literal["eq", "ne", "non_empty", "empty"]


def _validate_label(value: str, field: str) -> None:
	if not isinstance(value, str) or not value.strip():
		raise PluginInitError(f"Declaration {field} must be a non-empty string")


def _validate_risk(value: str) -> None:
	if value not in ("safe", "moderate", "dangerous"):
		raise PluginInitError(f"Invalid declaration risk_level: {value!r}")


@dataclass(frozen=True)
class ConfigAvailability:
	"""A structured configuration gate. 结构化配置条件。"""

	key: str
	value: Any = None
	operator: AvailabilityOperator = "eq"

	def __post_init__(self) -> None:
		_validate_label(self.key, "availability key")
		if self.operator not in ("eq", "ne", "non_empty", "empty"):
			raise PluginInitError(f"Invalid availability operator: {self.operator!r}")
		if self.operator in {"non_empty", "empty"} and self.value is not None:
			raise PluginInitError(f"Availability operator {self.operator} does not accept a value")
		if self.operator in {"eq", "ne"} and not isinstance(self.value, (str, int, float, bool, type(None))):
			raise PluginInitError("Availability value must be a JSON scalar")


@dataclass(frozen=True)
class ResourceAvailability:
	"""A gate on a declared resource or one of its capabilities. 已声明资源或其能力的出现条件。"""

	resource: str
	attribute: str = ""

	def __post_init__(self) -> None:
		_validate_label(self.resource, "availability resource")
		if not isinstance(self.attribute, str):
			raise PluginInitError("availability attribute must be a string")
		if self.attribute:
			_validate_label(self.attribute, "availability attribute")


ToolAvailability = ConfigAvailability | ResourceAvailability | None


@dataclass(frozen=True)
class ToolDeclaration:
	"""Complete static tool metadata. 完整的工具静态元数据。"""

	name: str
	display_name: str
	display_name_en: str
	capability: str = ""
	risk_level: DeclarationRisk = "safe"
	produces_file_changes: bool = False
	description: str = dataclass_field(kw_only=True)
	parameters: dict[str, Any] = dataclass_field(kw_only=True)
	invocation: ToolInvocation = dataclass_field(kw_only=True)
	availability: ToolAvailability = dataclass_field(kw_only=True)
	loadable: bool = dataclass_field(default=False, kw_only=True)

	def __post_init__(self) -> None:
		self._validate()

	def _validate(self) -> None:
		if type(self.loadable) is not bool:
			raise PluginInitError("loadable must be a boolean")
		if self.availability is not None and not isinstance(
			self.availability, (ConfigAvailability, ResourceAvailability)
		):
			raise PluginInitError("availability must be a structured condition or None")
		if self.invocation not in ("agent", "standalone"):
			raise PluginInitError("invocation must be agent or standalone")
		_validate_label(self.name, "tool name")
		_validate_label(self.display_name, "display_name")
		_validate_label(self.display_name_en, "display_name_en")
		_validate_label(self.description, "description")
		if not isinstance(self.parameters, dict):
			raise PluginInitError("parameters must be a JSON Schema object")
		try:
			Draft202012Validator.check_schema(self.parameters)
		except SchemaError as error:
			raise PluginInitError(f"参数 JSON Schema 非法：{error}") from error
		object.__setattr__(self, "parameters", deepcopy(self.parameters))
		if not isinstance(self.capability, str):
			raise PluginInitError("Declaration capability must be a string")
		if self.capability:
			_validate_label(self.capability, "capability")
		_validate_risk(self.risk_level)
		if type(self.produces_file_changes) is not bool:
			raise PluginInitError("produces_file_changes must be a boolean")


@dataclass(frozen=True)
class CapabilityDeclaration:
	"""Capability risk metadata; never an authorization grant. 能力风险元数据，不代表授予权限。"""

	name: str
	risk_level: DeclarationRisk

	def __post_init__(self) -> None:
		_validate_label(self.name, "capability name")
		_validate_risk(self.risk_level)


@dataclass(frozen=True)
class PluginDeclaration:
	"""Immutable host-facing declaration. 面向宿主的不可变声明。"""

	name: str
	display_name: str
	display_name_en: str
	description: str
	description_en: str
	tools: tuple[ToolDeclaration, ...]
	capabilities: tuple[CapabilityDeclaration, ...]
	depends_on: tuple[str, ...]
	category: PluginCategory
	required_services: tuple[str, ...] = ()
	required_resources: tuple[str, ...] = ()
	optional_resources: tuple[str, ...] = ()
	dynamic_tools: bool = False
	host_operations: tuple[str, ...] = ()
	exclusive_host_operations: tuple[str, ...] = ()

	def __post_init__(self) -> None:
		_validate_label(self.name, "plugin name")
		for field in ("display_name", "display_name_en", "description", "description_en"):
			_validate_label(getattr(self, field), field)
		self._validate_requirements()
		for field, item_type in (("tools", ToolDeclaration), ("capabilities", CapabilityDeclaration)):
			items = getattr(self, field)
			if not isinstance(items, tuple) or any(not isinstance(item, item_type) for item in items):
				raise PluginInitError(f"Plugin {self.name} {field} must be a tuple of {item_type.__name__}")
			if len({item.name for item in items}) != len(items):
				raise PluginInitError(f"Plugin {self.name} declares duplicate {field}")
		if not isinstance(self.host_operations, tuple) or len(set(self.host_operations)) != len(self.host_operations):
			raise PluginInitError("host_operations must be a tuple of unique names")
		for operation in self.host_operations:
			_validate_label(operation, "host operation")
		if (
			not isinstance(self.exclusive_host_operations, tuple)
			or len(set(self.exclusive_host_operations)) != len(self.exclusive_host_operations)
			or any(name not in self.host_operations for name in self.exclusive_host_operations)
		):
			raise PluginInitError("exclusive_host_operations must name unique declared host operations")
		capabilities = {item.name for item in self.capabilities}
		for tool in self.tools:
			tool._validate()
			if tool.capability and tool.capability not in capabilities:
				raise PluginInitError(
					f"Plugin {self.name} tool {tool.name} uses undeclared capability {tool.capability}"
				)
		if not isinstance(self.depends_on, tuple):
			raise PluginInitError(f"Plugin {self.name} depends_on must be a tuple")
		for dependency in self.depends_on:
			_validate_label(dependency, "dependency")
		if not isinstance(self.dynamic_tools, bool):
			raise PluginInitError(f"Plugin {self.name} dynamic_tools must be a boolean")
		if self.category == "strategy" and self.tools:
			raise PluginInitError(f"Strategy plugin {self.name} cannot declare tools")

	def _validate_requirements(self) -> None:
		if self.category not in ("strategy", "resource", "capability"):
			raise PluginInitError("Plugin category must be strategy, resource or capability")
		for field in ("required_services", "required_resources", "optional_resources"):
			items = getattr(self, field)
			if not isinstance(items, tuple) or len(set(items)) != len(items):
				raise PluginInitError(f"{field} must be a tuple of unique names")
			for name in items:
				_validate_label(name, field)
		if set(self.required_resources) & set(self.optional_resources):
			raise PluginInitError("required_resources and optional_resources must be disjoint")

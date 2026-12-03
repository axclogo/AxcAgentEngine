"""Static plugin metadata, independent of runtime resources. 不依赖运行资源的插件静态声明。"""

from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Literal

from axc_agent_engine.extensions.errors import PluginInitError

DeclarationRisk = Literal["safe", "moderate", "dangerous"]


def _validate_label(value: str, field: str) -> None:
	if not isinstance(value, str) or not value.strip():
		raise PluginInitError(f"Declaration {field} must be a non-empty string")


def _validate_risk(value: str) -> None:
	if value not in ("safe", "moderate", "dangerous"):
		raise PluginInitError(f"Invalid declaration risk_level: {value!r}")


@dataclass(frozen=True)
class ToolDeclaration:
	"""Static availability: loadable selects by name; condition describes automatic gates. 静态声明：可选名加载及出现条件。"""

	name: str
	display_name: str
	description: str = dataclass_field(kw_only=True)
	capability: str = ""
	risk_level: DeclarationRisk = "safe"
	produces_file_changes: bool = False
	loadable: bool = dataclass_field(default=False, kw_only=True)
	condition: str = dataclass_field(default="", kw_only=True)

	def __post_init__(self) -> None:
		if type(self.loadable) is not bool:
			raise PluginInitError("loadable must be a boolean")
		if not isinstance(self.condition, str):
			raise PluginInitError("condition must be a string")
		_validate_label(self.name, "tool name")
		_validate_label(self.display_name, "display_name")
		_validate_label(self.description, "description")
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
	tools: tuple[ToolDeclaration, ...]
	capabilities: tuple[CapabilityDeclaration, ...]
	depends_on: tuple[str, ...]
	kind: Literal["behavior", "strategy"] = "behavior"
	required_services: tuple[str, ...] = ()
	required_resources: tuple[str, ...] = ()
	dynamic_tools: bool = False
	host_operations: tuple[str, ...] = ()
	exclusive_host_operations: tuple[str, ...] = ()

	def __post_init__(self) -> None:
		_validate_label(self.name, "plugin name")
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
			_validate_label(tool.description, "description")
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

	def _validate_requirements(self) -> None:
		if self.kind not in ("behavior", "strategy"):
			raise PluginInitError("Plugin kind must be behavior or strategy")
		for field in ("required_services", "required_resources"):
			items = getattr(self, field)
			if not isinstance(items, tuple) or len(set(items)) != len(items):
				raise PluginInitError(f"{field} must be a tuple of unique names")
			for name in items:
				_validate_label(name, field)

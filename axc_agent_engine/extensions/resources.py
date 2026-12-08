"""Shared resource registry for engine plugins. 引擎插件使用的共享资源注册表。"""

from __future__ import annotations

from typing import Any

from axc_agent_engine.extensions.errors import AxcError, InvalidArgumentError, NotFoundError, StateConflictError


class ResourceError(AxcError):
	"""Base error for resource registry failures. 资源注册错误基类。"""


class ResourceNotFoundError(ResourceError, NotFoundError):
	"""Raised when a required resource is missing. 缺少必要资源。"""


class ResourceTypeError(ResourceError, InvalidArgumentError):
	"""Raised when a resource does not match the requested type. 资源与请求的类型不匹配。"""


class DuplicateResourceError(ResourceError, StateConflictError):
	"""Raised when registering a duplicate resource without replace=True. 重复注册资源且未显式允许替换。"""


class UndeclaredResourceError(ResourceError, InvalidArgumentError):
	"""Raised when a plugin accesses a resource outside its declaration. 插件访问未声明资源。"""


class ResourceRegistry:
	"""Small typed-name container for host-owned shared resources. 按名称和类型查找宿主持有的共享资源。"""

	def __init__(self, initial: dict[str, object] | None = None) -> None:
		self._resources: dict[str, object] = {}
		for name, resource in (initial or {}).items():
			self.register(name, resource)

	@staticmethod
	def _validate_name(name: str) -> None:
		if not isinstance(name, str) or not name.strip():
			raise InvalidArgumentError("resource name must be a nonempty string")

	def register(self, name: str, resource: object, *, replace: bool = False) -> None:
		self._validate_name(name)
		if name in self._resources and not replace:
			raise DuplicateResourceError(f"Resource already registered: {name}")
		self._resources[name] = resource

	def get(self, name: str, expected_type: type | None = None) -> Any | None:
		self._validate_name(name)
		resource = self._resources.get(name)
		if resource is None:
			return None
		self._validate_type(name, resource, expected_type)
		return resource

	def require(self, name: str, expected_type: type | None = None) -> Any:
		resource = self.get(name, expected_type)
		if resource is None:
			raise ResourceNotFoundError(f"Resource not found: {name}")
		return resource

	def names(self) -> tuple[str, ...]:
		return tuple(sorted(self._resources))

	def as_dict(self) -> dict[str, object]:
		return dict(self._resources)

	def _validate_type(self, name: str, resource: object, expected_type: type | None) -> None:
		if expected_type is not None and not isinstance(resource, expected_type):
			expected = expected_type.__name__
			actual = type(resource).__name__
			raise ResourceTypeError(f"Resource '{name}' expected {expected}, got {actual}")


class DeclaredResourceRegistry(ResourceRegistry):
	"""Read-only resource view limited to one plugin's declaration. 仅限于单个插件声明范围的只读资源视图。"""

	def __init__(self, source: ResourceRegistry, required: tuple[str, ...], optional: tuple[str, ...]) -> None:
		self._source = source
		self._allowed = frozenset(required) | frozenset(optional)
		for name in required:
			source.require(name)

	def _require_declared(self, name: str) -> None:
		self._validate_name(name)
		if name not in self._allowed:
			raise UndeclaredResourceError(f"Resource was not declared by the plugin: {name}")

	def register(self, name: str, resource: object, *, replace: bool = False) -> None:
		raise UndeclaredResourceError("Plugin resource views cannot register host resources")

	def get(self, name: str, expected_type: type | None = None) -> Any | None:
		self._require_declared(name)
		return self._source.get(name, expected_type)

	def require(self, name: str, expected_type: type | None = None) -> Any:
		self._require_declared(name)
		return self._source.require(name, expected_type)

	def names(self) -> tuple[str, ...]:
		return tuple(name for name in self._source.names() if name in self._allowed)

	def as_dict(self) -> dict[str, object]:
		return {name: self._source.require(name) for name in self.names()}


def ensure_resource_registry(resources: dict[str, object] | ResourceRegistry | None) -> ResourceRegistry:
	"""Normalize public resource input into a ResourceRegistry. 将公共入口的资源转换为资源注册表。"""
	if resources is None:
		return ResourceRegistry()
	if isinstance(resources, ResourceRegistry):
		return resources
	return ResourceRegistry(resources)

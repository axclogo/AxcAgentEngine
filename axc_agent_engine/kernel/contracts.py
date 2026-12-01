"""Generic plugin contracts without product concepts. 不包含产品概念的通用插件契约。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Generic, TypeVar

from axc_agent_engine.kernel.manifest import PluginManifest

if TYPE_CHECKING:
	from axc_agent_engine.kernel.scope import Scope

T = TypeVar("T")
Cleanup = Callable[[], None | Awaitable[None]]
Handler = Callable[[object], object | Awaitable[object]]


@dataclass(frozen=True)
class ServiceKey(Generic[T]):
	"""A stable service name and optional runtime contract. 稳定服务名称与可选运行时契约。"""

	name: str
	expected_type: type | None = None

	def __post_init__(self) -> None:
		if not self.name.strip():
			raise ValueError("Service name must not be empty")


def resolve_interfaces(
	manifest: PluginManifest, services: tuple[ServiceKey, ...]
) -> tuple[tuple[ServiceKey, ...], tuple[ServiceKey, ...]]:
	"""Resolve manifest IDs against explicit Python contracts. 用显式 Python 契约解析清单接口 ID。"""
	if not isinstance(manifest, PluginManifest):
		raise TypeError("Plugin requires an explicitly parsed PluginManifest")
	if not isinstance(services, tuple) or not all(isinstance(key, ServiceKey) for key in services):
		raise TypeError("Plugin services must be a tuple of typed ServiceKey bindings")
	bindings = {key.name: key for key in services}
	if len(bindings) != len(services):
		raise ValueError(f"Duplicate interface bindings: {manifest.id}")
	expected = set(manifest.provides) | set(manifest.requires)
	if expected != bindings.keys():
		raise ValueError(
			f"Interface bindings mismatch: missing={sorted(expected - bindings.keys())}, "
			f"unknown={sorted(bindings.keys() - expected)}"
		)
	return tuple(bindings[name] for name in manifest.provides), tuple(bindings[name] for name in manifest.requires)


@dataclass(frozen=True)
class Plugin:
	"""Bind validated metadata to code and typed interfaces. 把验证后的元数据绑定到代码和类型接口。"""

	manifest: PluginManifest
	setup: Callable[[Scope], None | Awaitable[None]]
	services: tuple[ServiceKey, ...] = ()
	_provides: tuple[ServiceKey, ...] = field(init=False, repr=False)
	_requires: tuple[ServiceKey, ...] = field(init=False, repr=False)

	def __post_init__(self) -> None:
		if not callable(self.setup):
			raise TypeError("Plugin setup must be callable")
		provided, required = resolve_interfaces(self.manifest, self.services)
		object.__setattr__(self, "_provides", provided)
		object.__setattr__(self, "_requires", required)

	@property
	def id(self) -> str:
		return self.manifest.id

	@property
	def name(self) -> str:
		return self.manifest.name

	@property
	def provides(self) -> tuple[ServiceKey, ...]:
		return self._provides

	@property
	def requires(self) -> tuple[ServiceKey, ...]:
		return self._requires

"""Plugin system. 插件系统。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
	from axc_agent_engine.extensions.agent_ports import Agent
	from axc_agent_engine.extensions.artifacts import ArtifactStore
	from axc_agent_engine.extensions.model_provider import LLMProvider
	from axc_agent_engine.extensions.runtime_ports import ToolRegistryPort
	from axc_agent_engine.extensions.storage import KVStore, MessageBus, MessagePersistence, SpanStore

from axc_agent_engine.extensions.resources import ResourceRegistry
from axc_agent_engine.kernel import Scope


@dataclass(frozen=True)
class ModelInfo:
	"""Model names visible to plugins at initialize/runtime. 插件在初始化和运行时可见的模型名称。"""

	default: str = ""
	fallback: str = ""
	utility: str = ""
	active: str = ""

	def to_dict(self) -> dict[str, str]:
		return asdict(self)


@dataclass(frozen=True)
class AgentInfo:
	"""Agent metadata visible to plugins at initialize/runtime. 插件在初始化和运行时可见的 Agent 元数据。"""

	name: str = ""
	description: str = ""
	workspace: str = ""
	session_id: str = ""
	strategy: str = ""

	def to_dict(self) -> dict[str, str]:
		return asdict(self)


@dataclass
class PluginContext:
	"""Engine resources available during plugin initialization.
	插件初始化阶段可访问的 Engine 上下文。"""

	default_model: LLMProvider | None = None
	fallback_model: LLMProvider | None = None
	utility_model: LLMProvider | None = None
	tool_registry: ToolRegistryPort | None = None
	kv_store: KVStore | None = None
	message_persistence: MessagePersistence | None = None
	span_store: SpanStore | None = None
	message_bus: MessageBus | None = None
	artifact_store: ArtifactStore | None = None
	resources: ResourceRegistry = field(default_factory=ResourceRegistry)
	capabilities: Scope | None = None
	workspace: str = ""
	agent_getter: Callable[[str], Agent | None] | None = None
	agent_lister: Callable[[], list[Agent]] | None = None
	model_info: ModelInfo = field(default_factory=ModelInfo)
	agent_info: AgentInfo = field(default_factory=AgentInfo)

	@property
	def model_name(self) -> str:
		"""Primary model name for plugin initialization-time decisions. 供插件初始化使用的主模型名称。"""
		return self.model_info.default

	@property
	def agent_name(self) -> str:
		"""Current agent name for plugin initialization-time decisions. 供插件初始化使用的当前 Agent 名称。"""
		return self.agent_info.name

	def get_agent(self, name: str) -> Agent:
		"""Return a loaded Agent or raise NotFoundError. 返回已加载 Agent；不存在时抛 NotFoundError。"""
		from axc_agent_engine.extensions.errors import NotFoundError

		agent = self.find_agent(name)
		if agent is None:
			raise NotFoundError(f"Agent not found: {name}")
		return agent

	def find_agent(self, name: str) -> Agent | None:
		"""Look up a loaded agent by name.
		按名称获取 Agent。"""
		if self.agent_getter is not None:
			return self.agent_getter(name)
		return None

	def list_agents(self) -> list[Agent]:
		"""List agents loaded in the engine.
		列出 engine 中所有已加载 Agent。"""
		if self.agent_lister is not None:
			return self.agent_lister()
		return []


def model_info_from_models(
	default_model: LLMProvider | None,
	fallback_model: LLMProvider | None = None,
	utility_model: LLMProvider | None = None,
	active_model: LLMProvider | None = None,
) -> ModelInfo:
	"""Build plugin-facing metadata from provider contracts. 从模型供应方契约提取插件可见信息。"""
	default = _provider_model_name(default_model)
	fallback = _provider_model_name(fallback_model)
	utility = _provider_model_name(utility_model)
	active = _provider_model_name(active_model) or default
	return ModelInfo(default=default, fallback=fallback, utility=utility, active=active)


def _provider_model_name(provider: LLMProvider | None) -> str:
	if provider is None:
		return ""
	from axc_agent_engine.extensions.errors import InvalidArgumentError

	model = provider.model
	if not isinstance(model, str):
		raise InvalidArgumentError("LLMProvider.model must be a string property")
	return model


def agent_info_from_runtime(
	name: str = "", description: str = "", workspace: str = "", session_id: str = "", strategy: str = ""
) -> AgentInfo:
	"""Build plugin-facing agent metadata. 构建插件可见的 Agent 元数据。"""
	return AgentInfo(
		name=str(name or ""),
		description=str(description or ""),
		workspace=str(workspace or ""),
		session_id=str(session_id or ""),
		strategy=str(strategy or ""),
	)

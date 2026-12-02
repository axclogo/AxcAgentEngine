"""Typed runtime service contracts independent of implementations. 独立于实现的强类型运行时服务契约。"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING, Protocol, cast

from axc_agent_engine.extensions.agent_ports import Agent, AgentLifecycle, HookManagerPort
from axc_agent_engine.extensions.events import Event
from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.policy import PolicyDecision, PolicyEvaluator
from axc_agent_engine.extensions.runtime_ports import MessageStorePort, ToolRegistryPort
from axc_agent_engine.extensions.strategy import ReActTurnResult, StrategyRuntime
from axc_agent_engine.extensions.tool_call import ToolCallRuntime
from axc_agent_engine.extensions.tool_result import ToolResult
from axc_agent_engine.extensions.workflow import WorkflowRuntime
from axc_agent_engine.kernel import Kernel, ServiceKey

if TYPE_CHECKING:
	from axc_agent_engine.extensions.agent import AgentDefinition, AgentResources
	from axc_agent_engine.extensions.agent_ports import ExecutorPort, HostRuntime
	from axc_agent_engine.extensions.base import BasePlugin
	from axc_agent_engine.extensions.host import ConcurrencyConfig, HostServices
	from axc_agent_engine.extensions.model_provider import LLMProvider
	from axc_agent_engine.extensions.models import AgentModels
	from axc_agent_engine.extensions.registry import PluginRegistryPort
	from axc_agent_engine.extensions.resources import ResourceRegistry
	from axc_agent_engine.extensions.runtime_ports import (
		ModelCallerPort,
		SessionManagerPort,
	)
	from axc_agent_engine.extensions.storage import MessagePersistence
	from axc_agent_engine.extensions.strategy import (
		ExecutionLoop,
		ExecutionStrategyPlugin,
		StepLoop,
	)
	from axc_agent_engine.extensions.tool_names import ToolNameMappingConfig


class AgentFactory(Protocol):
	def __call__(
		self,
		plugins: list[BasePlugin],
		*,
		definition: AgentDefinition,
		models: AgentModels,
		resources: AgentResources | None = None,
	) -> AgentLifecycle: ...


class AgentHostFactory(Protocol):
	def __call__(
		self,
		*,
		kernel: Kernel,
		resources: dict[str, object] | ResourceRegistry | None = None,
		concurrency: ConcurrencyConfig | None = None,
		plugin_registry: PluginRegistryPort | None = None,
		services: HostServices | None = None,
	) -> HostRuntime: ...


class ExecutorFactory(Protocol):
	def __call__(
		self,
		llm_caller: ModelCallerPort,
		registry: ToolRegistryPort,
		plugin_manager: HookManagerPort,
		ctx: ExecutionContext,
		strategy: ExecutionStrategyPlugin | None = None,
	) -> ExecutorPort: ...


class ModelCallerFactory(Protocol):
	def __call__(
		self, primary: LLMProvider, fallback: LLMProvider | None, plugin_manager: HookManagerPort
	) -> ModelCallerPort: ...


class SessionFactory(Protocol):
	def __call__(
		self,
		identity_seed: str,
		max_sessions: int = 1000,
		ttl: int = 3600,
		persistence: MessagePersistence | None = None,
	) -> SessionManagerPort: ...


class ToolRegistryFactory(Protocol):
	def __call__(self, name_mapping: ToolNameMappingConfig | None = None) -> ToolRegistryPort: ...


class ReActLoopFactory(Protocol):
	def __call__(
		self, runtime: StrategyRuntime, handoff: Callable[[dict, str], AsyncIterator[Event] | None] | None = None
	) -> ExecutionLoop: ...


class ReActStepFactory(Protocol):
	def __call__(
		self,
		llm_caller: ModelCallerPort,
		registry: ToolRegistryPort,
		plugin_manager: HookManagerPort,
		ctx: ExecutionContext,
		messages: MessageStorePort,
	) -> StepLoop: ...


CALLABLE_TYPE = cast(type, Callable)
AGENT_FACTORY = ServiceKey[AgentFactory]("runtime.agent_factory", CALLABLE_TYPE)
AGENT_HOST_FACTORY = ServiceKey[AgentHostFactory]("runtime.agent_host_factory", CALLABLE_TYPE)
AGENT_LOOKUP = ServiceKey[Callable[[str], Agent | None]]("runtime.agent_lookup", CALLABLE_TYPE)
EXECUTOR_FACTORY = ServiceKey[ExecutorFactory]("runtime.executor_factory", CALLABLE_TYPE)
MODEL_CALLER_FACTORY = ServiceKey[ModelCallerFactory]("runtime.model_caller_factory", CALLABLE_TYPE)
SESSION_FACTORY = ServiceKey[SessionFactory]("runtime.session_factory", CALLABLE_TYPE)
MESSAGE_STORE_FACTORY = ServiceKey[Callable[[], MessageStorePort]]("runtime.message_store_factory", CALLABLE_TYPE)
TOOL_REGISTRY_FACTORY = ServiceKey[ToolRegistryFactory]("runtime.tool_registry_factory", CALLABLE_TYPE)
TOOL_EXECUTOR = ServiceKey[
	Callable[[list[dict], ToolRegistryPort, HookManagerPort, ExecutionContext], Awaitable[list[ToolResult]]]
]("runtime.tool_executor", CALLABLE_TYPE)
WORKFLOW_FACTORY = ServiceKey[Callable[[], WorkflowRuntime]]("runtime.workflow_factory", CALLABLE_TYPE)
MODEL_RUN = ServiceKey[Callable[[ExecutionContext, HookManagerPort], AbstractContextManager[None]]](
	"runtime.model_run", CALLABLE_TYPE
)
MODEL_TURN = ServiceKey[Callable[[StrategyRuntime, str], AsyncIterator[Event | ReActTurnResult]]](
	"runtime.model_turn", CALLABLE_TYPE
)
REACT_LOOP_FACTORY = ServiceKey[ReActLoopFactory]("runtime.react_loop_factory", CALLABLE_TYPE)
REACT_STEP_FACTORY = ServiceKey[ReActStepFactory]("runtime.react_step_factory", CALLABLE_TYPE)

AGENT_RUNTIME_SERVICES: tuple[ServiceKey, ...] = (
	EXECUTOR_FACTORY,
	MODEL_CALLER_FACTORY,
	SESSION_FACTORY,
	MESSAGE_STORE_FACTORY,
	TOOL_REGISTRY_FACTORY,
	TOOL_EXECUTOR,
	WORKFLOW_FACTORY,
	MODEL_RUN,
)

TOOL_POLICY = ServiceKey[Callable[[ExecutionContext, ToolCallRuntime], PolicyDecision]](
	"runtime.tool_policy", CALLABLE_TYPE
)
TOOL_POLICY_FACTORY = ServiceKey[Callable[[frozenset[str]], PolicyEvaluator]](
	"runtime.tool_policy_factory", CALLABLE_TYPE
)

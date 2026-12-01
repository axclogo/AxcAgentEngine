"""Agent identity and explicit instance resources. Agent 身份与显式实例资源。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from axc_agent_engine.extensions.execution import ExecutionServices
from axc_agent_engine.extensions.input import InputProvider
from axc_agent_engine.extensions.schema import RuntimeConfig
from axc_agent_engine.extensions.workflow import WorkflowRuntime
from axc_agent_engine.kernel import Scope

if TYPE_CHECKING:
	from axc_agent_engine.extensions.runtime_ports import SessionManagerPort, ToolRegistryPort


class ExecutionAdmission(Protocol):
	def slot(self) -> AbstractAsyncContextManager[None]: ...


@dataclass(frozen=True)
class AgentDefinition:
	"""Agent identity and declarative behavior. Agent 身份与声明式行为。"""

	name: str
	description: str
	system_prompt: str
	runtime: RuntimeConfig
	metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class AgentScheduling:
	"""Shared admission and workflow execution ports. 共享准入与工作流执行端口。"""

	engine_limiter: ExecutionAdmission | None = None
	workflow_runtime: WorkflowRuntime | None = None


@dataclass(frozen=True)
class AgentResources:
	"""Scope ownership is explicit; only bundles may assemble defaults. 作用域归属显式，默认装配仅由组合层选择。"""

	session_manager: SessionManagerPort | None = None
	registry: ToolRegistryPort | None = None
	services: ExecutionServices | None = None
	input_provider: InputProvider | None = None
	scheduling: AgentScheduling | None = None
	scope: Scope | None = None
	release: Callable[[], Awaitable[None]] | None = None

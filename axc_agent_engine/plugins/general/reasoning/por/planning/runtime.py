"""PlanRuntime — PORRunner 使用的单一依赖对象。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from axc_agent_engine.extensions.checkpoint import CheckpointStatus
from axc_agent_engine.extensions.runtime_services import ReActStepFactory

if TYPE_CHECKING:
	from axc_agent_engine.extensions.agent_ports import HookManagerPort
	from axc_agent_engine.extensions.execution import ExecutionContext
	from axc_agent_engine.extensions.runtime_ports import MessageStorePort, ModelCallerPort, ToolRegistryPort


DEFAULT_PARALLEL_STEPS = 4


@dataclass
class PlanRuntime:
	"""POR 执行所需的运行时依赖。"""

	llm_caller: ModelCallerPort
	message_store: MessageStorePort
	registry: ToolRegistryPort
	plugin_manager: HookManagerPort
	ctx: ExecutionContext
	step_factory: ReActStepFactory | None = None
	checkpoint: Callable[[str, CheckpointStatus, dict | None], Awaitable[None]] | None = None
	max_parallel_steps: int = DEFAULT_PARALLEL_STEPS

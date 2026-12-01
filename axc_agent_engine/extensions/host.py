"""Host inputs independent of Agent implementation. 独立于 Agent 实现的宿主输入。"""

from collections.abc import Callable
from dataclasses import dataclass

from axc_agent_engine.extensions.execution import ExecutionPorts, ExecutionServices
from axc_agent_engine.extensions.input import InputProvider
from axc_agent_engine.extensions.storage import KVStore, MessagePersistence, SpanStore
from axc_agent_engine.extensions.workflow import WorkflowRuntime
from axc_agent_engine.kernel import Kernel


@dataclass(frozen=True)
class ConcurrencyConfig:
	"""Host admission limits. 宿主准入限制。"""

	max_engine_concurrent_runs: int = 0
	queue_timeout: float = 0.0


@dataclass(frozen=True)
class HostStorage:
	"""Host-owned persistence ports. 宿主持有的持久化端口。"""

	kv_store: KVStore | None = None
	message_persistence: MessagePersistence | None = None
	span_store: SpanStore | None = None


@dataclass(frozen=True)
class HostServices:
	"""Host ports and an optional parent for explicit bundle composition. 宿主端口与组合层可选父内核。"""

	storage: HostStorage | None = None
	execution: ExecutionPorts | None = None
	input_provider: InputProvider | None = None
	workflow_runtime_factory: Callable[[], WorkflowRuntime] | None = None
	kernel: Kernel | None = None

	def __post_init__(self) -> None:
		if isinstance(self.execution, ExecutionServices) and any(
			getattr(self.execution, name) is not None for name in ("run_control", "capabilities", "event_queue")
		):
			raise ValueError("HostServices cannot inject runtime-owned run_control, capabilities or event_queue")

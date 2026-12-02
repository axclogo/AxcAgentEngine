"""Host inputs independent of Agent implementation. 独立于 Agent 实现的宿主输入。"""

import math
from dataclasses import dataclass

from axc_agent_engine.extensions.artifacts import ArtifactStore
from axc_agent_engine.extensions.commands import CommandExecutor
from axc_agent_engine.extensions.errors import InvalidArgumentError
from axc_agent_engine.extensions.input import InputProvider
from axc_agent_engine.extensions.policy import PolicyEvaluator
from axc_agent_engine.extensions.storage import (
	AuditSink,
	CheckpointStore,
	KVStore,
	MessageBus,
	MessagePersistence,
	SpanStore,
)


@dataclass(frozen=True)
class ConcurrencyConfig:
	"""Host admission limits. 宿主准入限制。"""

	max_concurrent_runs: int | None = None
	queue_timeout: float | None = None

	def __post_init__(self) -> None:
		if self.max_concurrent_runs is not None and (
			type(self.max_concurrent_runs) is not int or self.max_concurrent_runs <= 0
		):
			raise InvalidArgumentError("max_concurrent_runs must be a positive integer or None")
		if self.queue_timeout is not None and (
			isinstance(self.queue_timeout, bool)
			or not isinstance(self.queue_timeout, (int, float))
			or not math.isfinite(self.queue_timeout)
			or self.queue_timeout <= 0
		):
			raise InvalidArgumentError("queue_timeout must be positive seconds or None")


@dataclass(frozen=True)
class HostServices:
	"""Externally owned resources accepted by a Host. Host 接受且不接管所有权的外部资源。"""

	checkpoint_store: CheckpointStore | None = None
	message_store: MessagePersistence | None = None
	kv_store: KVStore | None = None
	span_store: SpanStore | None = None
	artifact_store: ArtifactStore | None = None
	audit_sink: AuditSink | None = None
	message_bus: MessageBus | None = None
	command_executor: CommandExecutor | None = None
	policy_evaluator: PolicyEvaluator | None = None
	input_provider: InputProvider | None = None

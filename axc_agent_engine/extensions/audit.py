"""Structured audit events for security-sensitive engine operations. 记录敏感操作的结构化审计事件。"""

from __future__ import annotations

import time
import uuid
from copy import deepcopy
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable


class AuditEventType(StrEnum):
	"""Audit event categories. 审计事件类别。"""

	TOOL_CALL_STARTED = "tool_call_started"
	TOOL_CALL_COMPLETED = "tool_call_completed"
	TOOL_CALL_REJECTED = "tool_call_rejected"
	TOOL_CALL_FAILED = "tool_call_failed"


@dataclass(frozen=True)
class AuditEvent:
	"""Machine-readable audit event. 机器可读的审计事件。"""

	event_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
	type: str = ""
	timestamp: float = field(default_factory=time.time)
	actor: str = ""
	session_id: str = ""
	tool_name: str = ""
	tool_call_id: str = ""
	capability: str = ""
	risk_level: str = ""
	allowed: bool = True
	duration_ms: int = 0
	error: dict[str, Any] = field(default_factory=dict)
	metadata: dict[str, Any] = field(default_factory=dict)

	def __post_init__(self) -> None:
		object.__setattr__(self, "error", deepcopy(self.error))
		object.__setattr__(self, "metadata", deepcopy(self.metadata))

	def to_dict(self) -> dict[str, Any]:
		return {
			"event_id": self.event_id,
			"type": self.type,
			"timestamp": self.timestamp,
			"actor": self.actor,
			"session_id": self.session_id,
			"tool_name": self.tool_name,
			"tool_call_id": self.tool_call_id,
			"capability": self.capability,
			"risk_level": self.risk_level,
			"allowed": self.allowed,
			"duration_ms": self.duration_ms,
			"error": deepcopy(self.error),
			"metadata": deepcopy(self.metadata),
		}


@runtime_checkable
class AuditSink(Protocol):
	"""Stores audit events. 存储审计事件。"""

	async def record(self, event: AuditEvent) -> None: ...

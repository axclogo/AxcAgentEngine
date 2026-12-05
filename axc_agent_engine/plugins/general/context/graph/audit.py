"""Graph audit event recording. 记录图操作的审计事件。"""

import time
from typing import TYPE_CHECKING

from axc_agent_engine.plugin_support.common import ToolAuditIdentity, ToolAuditOutcome

from ._config import GraphConfig

if TYPE_CHECKING:
	from axc_agent_engine.extensions.execution import ExecutionContext


class GraphAuditRecorder:
	def __init__(self, config: GraphConfig) -> None:
		self._config = config

	async def record(
		self,
		exec_ctx: "ExecutionContext | None",
		event_type: str,
		started: float,
		*,
		identity: ToolAuditIdentity,
		outcome: ToolAuditOutcome,
	) -> None:
		if not self._config.audit_enabled or not exec_ctx or exec_ctx.services.audit_sink is None:
			return
		from axc_agent_engine.extensions.audit import AuditEvent

		state_metadata = exec_ctx.state.metadata
		await exec_ctx.services.audit_sink.record(
			AuditEvent(
				type=event_type,
				actor=str(state_metadata.get("user_id") or state_metadata.get("agent_name") or ""),
				session_id=str(state_metadata.get("session_id") or ""),
				tool_name=identity.tool_name,
				capability=identity.capability,
				risk_level=identity.risk_level,
				allowed=outcome.allowed,
				duration_ms=int((time.time() - started) * 1000),
				error=outcome.error.to_dict() if outcome.error else {},
				metadata={**outcome.metadata, "namespace": self._config.namespace},
			)
		)

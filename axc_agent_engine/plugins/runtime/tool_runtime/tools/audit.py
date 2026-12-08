"""Record tool audit events without hiding storage failures. 记录工具审计事件，不掩盖存储失败。"""

from dataclasses import replace

from axc_agent_engine.extensions.audit import AuditEvent
from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.tool_call import ToolCallRuntime


async def audit_runtime(ctx: ExecutionContext, runtime: ToolCallRuntime, event: AuditEvent) -> None:
	sink = ctx.services.audit_sink
	if sink is None:
		return
	await sink.record(
		replace(
			event,
			actor=runtime.actor,
			session_id=runtime.session_id,
			tool_name=runtime.name,
			tool_call_id=runtime.tool_call_id,
			capability=runtime.tool_def.capability if runtime.tool_def else "",
			risk_level=runtime.effective_risk_level,
			metadata={**event.metadata, "initiator": runtime.initiator},
		)
	)

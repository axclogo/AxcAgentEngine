"""POR checkpoint serialization helpers. POR 计划与检查点之间的转换。"""

from __future__ import annotations

from typing import Any

from axc_agent_engine.extensions.schema import StepStatus
from axc_agent_engine.plugins.general.reasoning.por.planning.planner import Plan, create_plan, validate_plan


def plan_to_state(plan: Plan, current_step_id: int | None = None, phase: str = "por") -> dict[str, Any]:
	"""Serialize a Plan into checkpoint state. 将计划序列化为检查点状态。"""
	plan_payload = {
		"goal": plan.goal,
		"replan_count": plan.replan_count,
		"revision_step_id": plan.revision_step_id,
		"revision_reason": plan.revision_reason,
		"steps": [
			{
				"step_id": step.step_id,
				"description": step.description,
				"depends_on": list(step.depends_on),
				"tools_needed": list(step.tools_needed),
				"status": str(step.status.value if isinstance(step.status, StepStatus) else step.status),
				"result": step.result,
				"error": step.error,
			}
			for step in plan.steps
		],
	}
	return {
		"kind": "por",
		"phase": phase,
		"cursor": {"current_step_id": current_step_id},
		"payload": {"plan": plan_payload},
		"metadata": {},
	}


def plan_from_state(state: dict[str, Any]) -> Plan | None:
	"""Deserialize a Plan from checkpoint state. 从检查点还原计划。"""
	raw = state.get("payload", {}).get("plan")
	if raw is None:
		return None
	items = raw["steps"]
	plan = create_plan(raw["goal"], items)
	validate_plan(plan)
	plan.replan_count = raw.get("replan_count", 0)
	plan.revision_step_id = raw.get("revision_step_id")
	plan.revision_reason = raw.get("revision_reason", "")
	for step, item in zip(plan.steps, items, strict=True):
		step.status = StepStatus(item.get("status", StepStatus.PENDING))
		step.result = item.get("result", "")
		step.error = item.get("error", "")
	return plan

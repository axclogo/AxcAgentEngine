"""POR checkpoint serialization helpers. POR 计划与检查点之间的转换。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from axc_agent_engine.extensions.checkpoint import Checkpoint, CheckpointStatus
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


@dataclass(frozen=True)
class PlanCheckpointCursor:
	"""Durable run and plan position. 持久运行与计划位置。"""

	run_id: str
	sequence: int
	current_step_id: int | None = None


async def save_plan_checkpoint(
	store: Any,
	plan: Plan,
	status: CheckpointStatus = CheckpointStatus.RUNNING,
	metadata: dict[str, Any] | None = None,
	*,
	cursor: PlanCheckpointCursor,
) -> None:
	"""Persist a POR checkpoint through the generic CheckpointStore protocol. 通过宿主提供的检查点存储持久化 POR 进度。"""
	if store is None or not cursor.run_id:
		return
	checkpoint_metadata = metadata or {}
	state = plan_to_state(
		plan, current_step_id=cursor.current_step_id, phase=str(checkpoint_metadata.get("phase") or "por")
	)
	state["metadata"] = dict(checkpoint_metadata)
	await store.save_checkpoint(
		Checkpoint(
			run_id=cursor.run_id,
			sequence=cursor.sequence,
			status=status,
			kind="por",
			state=state,
			metadata=checkpoint_metadata,
		)
	)

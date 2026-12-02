"""Revise a plan without rewriting completed effects. 重规划不改写已经完成的副作用。"""

import json
from dataclasses import replace
from typing import Any

from axc_agent_engine.extensions.constants import MAX_REPLAN_COUNT
from axc_agent_engine.extensions.errors import SchemaError
from axc_agent_engine.extensions.model_calls import auxiliary_text
from axc_agent_engine.extensions.schema import StepStatus
from axc_agent_engine.plugins.general.reasoning.por.planning.planner import Plan, create_plan, validate_plan
from axc_agent_engine.plugins.general.reasoning.por.planning.prompts import REPLAN_PROMPT


def should_replan(plan: Plan) -> bool:
	return plan.replan_count < MAX_REPLAN_COUNT


async def replan(plan: Plan, failed_step_id: int, llm: Any = None) -> Plan:
	if llm is None:
		raise ValueError("POR replanning requires an explicitly supplied utility model")
	if not should_replan(plan):
		raise SchemaError("POR replanning limit exceeded")
	trigger = next(step for step in plan.steps if step.step_id == failed_step_id)
	completed = "\n".join(f"Step {s.step_id}: {s.result}" for s in plan.steps if s.status == StepStatus.DONE)
	pending = "\n".join(f"Step {s.step_id}: {s.description}" for s in plan.steps if s.status == StepStatus.PENDING)
	prompt = REPLAN_PROMPT.format(
		goal=plan.goal,
		completed=completed,
		pending=pending,
		failed_id=failed_step_id,
		failed_error=plan.revision_reason or trigger.error,
	)
	new_steps = json.loads(await auxiliary_text(llm, prompt, purpose="planning.replanner"))
	if not isinstance(new_steps, list) or not new_steps:
		raise SchemaError("Replanning must return a nonempty step array")
	revision = create_plan(plan.goal, new_steps)
	kept = [s for s in plan.steps if s.status != StepStatus.PENDING]
	retired = {s.step_id for s in kept if s.status in (StepStatus.FAILED, StepStatus.SUPERSEDED)}
	if any(retired.intersection(s.depends_on) for s in revision.steps):
		raise SchemaError("New steps cannot depend on unsuccessful historical steps")
	revision.steps = [
		replace(s, status=StepStatus.SUPERSEDED) if s.step_id in retired else s for s in kept
	] + revision.steps
	validate_plan(revision)
	plan.steps = revision.steps
	plan.replan_count += 1
	plan.revision_step_id = None
	plan.revision_reason = ""
	return plan

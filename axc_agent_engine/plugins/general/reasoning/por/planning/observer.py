"""Strict step observations separate outcomes from plan decisions. 严格步骤观察区分执行结果与计划决策。"""

from dataclasses import dataclass
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, model_validator

from axc_agent_engine.extensions.model_calls import auxiliary_text
from axc_agent_engine.extensions.schema import StepStatus
from axc_agent_engine.plugins.general.reasoning.por.planning.prompts import OBSERVE_PROMPT


class StepObservation(BaseModel):
	model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
	step_id: int = 0
	step_ok: bool
	key_info: str = ""
	goal_achieved: bool
	action: Literal["continue", "replan", "done"]
	reason: str = ""

	@model_validator(mode="after")
	def consistent_decision(self) -> Self:
		if self.goal_achieved != (self.action == "done"):
			raise ValueError("goal_achieved must agree with action=done")
		if not self.step_ok and self.action != "replan":
			raise ValueError("A rejected step requires replanning")
		return self


@dataclass(frozen=True)
class StepOutcome:
	"""Immutable execution facts supplied to the observer. 提供给观察器的不可变执行事实。"""

	step_id: int
	step_status: StepStatus | str
	step_result: str
	step_description: str


async def observe_step(plan_goal: str, remaining_steps: int, llm: Any = None, *, step: StepOutcome) -> StepObservation:
	if llm is None:
		raise ValueError("POR observation requires an explicitly supplied utility model")
	prompt = OBSERVE_PROMPT.format(
		goal=plan_goal,
		step_id=step.step_id,
		description=step.step_description,
		result=step.step_result,
		remaining=remaining_steps,
		status=step.step_status,
	)
	data = StepObservation.model_validate_json(await auxiliary_text(llm, prompt, purpose="planning.observer"))
	if step.step_status in (StepStatus.FAILED, "failed") and data.step_ok:
		raise ValueError("Observation cannot declare failed execution successful")
	return data.model_copy(update={"step_id": step.step_id, "key_info": step.step_result})

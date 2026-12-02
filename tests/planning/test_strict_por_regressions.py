"""Reject ambiguous observations and preserve completed effects. 拒绝模糊观察并保留已完成副作用。"""

import json
from copy import deepcopy
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from axc_agent_engine.extensions.constants import MAX_REPLAN_COUNT
from axc_agent_engine.extensions.errors import SchemaError
from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.schema import StepStatus
from axc_agent_engine.plugins.general.reasoning.por.planning.checkpointing import plan_from_state, plan_to_state
from axc_agent_engine.plugins.general.reasoning.por.planning.observer import StepOutcome, observe_step
from axc_agent_engine.plugins.general.reasoning.por.planning.planner import Plan, PlanStep
from axc_agent_engine.plugins.general.reasoning.por.planning.por_runner import PORExecutionService
from axc_agent_engine.plugins.general.reasoning.por.planning.replanner import replan
from tests.models import TextProvider
from tests.planning.test_por_runner_edges import _runtime


@pytest.mark.parametrize(
	"changes",
	[
		{"step_ok": "false"},
		{"step_ok": 1},
		{"goal_achieved": "false"},
		{"action": "done"},
		{"goal_achieved": True},
		{"action": "unknown"},
		{"step_ok": False},
		{"unexpected": True},
		{"reason": None},
	],
)
async def test_observer_rejects_coercion_and_contradictory_actions(changes):
	payload = {"step_ok": True, "goal_achieved": False, "action": "continue", **changes}
	model = TextProvider(AsyncMock(return_value=json.dumps(payload)))
	with pytest.raises(ValidationError):
		await observe_step(
			plan_goal="goal",
			remaining_steps=2,
			llm=model,
			step=StepOutcome(step_id=1, step_status=StepStatus.DONE, step_result="result", step_description="step"),
		)


@pytest.mark.parametrize("payload", ["", "null", "[]", "{}", "not json", '{"step_ok":true}'])
async def test_observer_requires_complete_structured_reply(payload):
	with pytest.raises(ValidationError):
		await observe_step(
			plan_goal="goal",
			remaining_steps=1,
			llm=TextProvider(AsyncMock(return_value=payload)),
			step=StepOutcome(step_id=1, step_status=StepStatus.DONE, step_result="result", step_description="step"),
		)


async def test_failed_execution_cannot_be_reclassified_as_success():
	model = TextProvider(AsyncMock(return_value='{"step_ok":true,"goal_achieved":true,"action":"done"}'))
	with pytest.raises(ValueError, match="failed execution"):
		await observe_step(
			plan_goal="goal",
			remaining_steps=0,
			llm=model,
			step=StepOutcome(
				step_id=1, step_status=StepStatus.FAILED, step_result="write failed", step_description="step"
			),
		)
	assert "failed" in model.ask.call_args.args[0]


async def test_successful_step_replan_keeps_result_and_checkpoint_trigger():
	ctx = ExecutionContext()
	runtime = _runtime(ctx)
	ctx.utility_model = TextProvider(
		AsyncMock(return_value='{"step_ok":true,"goal_achieved":false,"action":"replan","reason":"new evidence"}')
	)
	service = PORExecutionService(runtime)
	step = PlanStep(1, "write once", status=StepStatus.DONE)
	service._plan = Plan("deliver", [step, PlanStep(2, "old next", depends_on=[1])])
	_, achieved = await service._handle_step_result(step, "receipt-123")
	assert not achieved and step.status == StepStatus.DONE and step.result == "receipt-123"
	saved = plan_from_state(plan_to_state(service._plan, phase="step_done"))
	assert saved.revision_step_id == 1 and saved.revision_reason == "new evidence"
	model = TextProvider(AsyncMock(return_value='[{"step_id":3,"description":"new next","depends_on":[1]}]'))
	await replan(saved, 1, model)
	assert [(s.step_id, s.status) for s in saved.steps] == [(1, StepStatus.DONE), (3, StepStatus.PENDING)]
	assert saved.steps[0].result == "receipt-123" and saved.revision_step_id is None


@pytest.mark.parametrize(
	"reply",
	[
		"[]",
		"{}",
		"null",
		"bad",
		'[{"step_id":1,"description":"repeat"}]',
		'[{"step_id":4,"description":"depends on failed","depends_on":[2]}]',
		'[{"step_id":4,"description":"missing","depends_on":[99]}]',
		'[{"step_id":4,"description":"cycle","depends_on":[4]}]',
	],
)
async def test_invalid_replan_is_atomic(reply):
	plan = Plan(
		"goal",
		[
			PlanStep(1, "done", status=StepStatus.DONE, result="receipt"),
			PlanStep(2, "failed", status=StepStatus.FAILED),
			PlanStep(3, "pending"),
		],
		revision_step_id=2,
		revision_reason="repair",
	)
	before = deepcopy(plan)
	with pytest.raises((SchemaError, ValueError)):
		await replan(plan, 2, TextProvider(AsyncMock(return_value=reply)))
	assert plan == before


async def test_exhausted_replan_budget_never_calls_model():
	model = TextProvider(AsyncMock())
	plan = Plan("goal", [PlanStep(1, "failed", status=StepStatus.FAILED)], replan_count=MAX_REPLAN_COUNT)
	with pytest.raises(SchemaError, match="limit"):
		await replan(plan, 1, model)
	model.ask.assert_not_awaited()


async def test_replan_retires_failed_steps_without_forging_completion():
	plan = Plan("goal", [PlanStep(1, "failed", status=StepStatus.FAILED, error="known failure")])
	await replan(plan, 1, TextProvider(AsyncMock(return_value='[{"step_id":2,"description":"correct"}]')))
	assert plan.steps[0].status == StepStatus.SUPERSEDED
	assert plan.steps[0].error == "known failure" and plan.steps[0].result == ""

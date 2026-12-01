"""Tool policy evaluation. 评估工具调用策略。"""

from __future__ import annotations

from axc_agent_engine.core.context import ExecutionContext
from axc_agent_engine.runtime.policy import CapabilityPolicyEvaluator, PolicyDecision, PolicyRequest
from axc_agent_engine.tasks.policy import task_policy
from axc_agent_engine.tools.runtime import ToolCallRuntime


def evaluate_tool_policy(ctx: ExecutionContext, runtime: ToolCallRuntime) -> PolicyDecision:
	evaluator = (
		CapabilityPolicyEvaluator(ctx.config.allowed_capabilities)
		if ctx.services.policy_evaluator is None
		else ctx.services.policy_evaluator
	)
	assert runtime.tool_def is not None
	request = PolicyRequest(
		agent_name=runtime.actor,
		session_id=runtime.session_id,
		tool_name=runtime.name,
		capability=runtime.tool_def.capability,
		risk_level=runtime.tool_def.risk_level,
		workspace=ctx.config.workspace,
		arguments=runtime.arguments,
	)
	decision = task_policy(request)
	return evaluator.evaluate(request) if decision.allowed else decision

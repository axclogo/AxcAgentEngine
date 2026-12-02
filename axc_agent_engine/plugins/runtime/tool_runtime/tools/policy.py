"""Tool policy evaluation. 评估工具调用策略。"""

from __future__ import annotations

from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.execution_hooks import current_execution_hooks
from axc_agent_engine.extensions.policy import PolicyDecision, PolicyRequest
from axc_agent_engine.extensions.tool_call import ToolCallRuntime
from axc_agent_engine.plugins.runtime.tool_runtime.capability_policy import CapabilityPolicyEvaluator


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
	decision = current_execution_hooks().policy(request)
	return evaluator.evaluate(request) if decision.allowed else decision

"""Public data contracts and reference implementations. 公共数据契约与参考实现。"""

from __future__ import annotations

from axc_agent_engine.extensions.policy import PolicyDecision, PolicyRequest


class CapabilityPolicyEvaluator:
	"""Default policy evaluator based on allowed capability names. 根据允许的能力名判断操作权限。"""

	def __init__(self, allowed_capabilities: set[str] | frozenset[str] | None = None) -> None:
		self._allowed_capabilities = frozenset(allowed_capabilities or [])

	def allows_capability(self, capability: str) -> bool:
		return not capability or capability in self._allowed_capabilities

	def evaluate(self, request: PolicyRequest) -> PolicyDecision:
		if self.allows_capability(request.capability):
			return PolicyDecision(allowed=True)
		return PolicyDecision(
			allowed=False,
			reason=f"Capability '{request.capability}' not allowed",
			code="policy.capability_not_allowed",
			metadata={
				"tool_name": request.tool_name,
				"capability": request.capability,
				"risk_level": request.risk_level,
				"agent_name": request.agent_name,
				"session_id": request.session_id,
			},
		)

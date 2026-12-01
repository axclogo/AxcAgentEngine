"""Risk assessment result contract. 风险评估结果契约。"""

from dataclasses import dataclass

from axc_agent_engine.extensions.schema import RiskLevel


@dataclass(frozen=True)
class RiskAssessment:
	level: RiskLevel
	reason: str = ""
	matched_rule: str = ""
	allowed: bool = True


from collections.abc import Callable
from typing import Protocol

from axc_agent_engine.kernel import ServiceKey


class RiskClassifierPort(Protocol):
	def __call__(
		self, tool_name: str, arguments: dict, static_risk: str = "safe", custom_rules: list[dict] | None = None
	) -> RiskLevel: ...


RISK_CLASSIFIER = ServiceKey[RiskClassifierPort]("risk.classify_tool")
SHELL_RISK_CLASSIFIER = ServiceKey[Callable[[str], RiskAssessment]]("risk.classify_shell")

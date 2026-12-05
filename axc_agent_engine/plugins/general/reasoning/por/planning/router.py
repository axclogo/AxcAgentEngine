"""Route por_first through planning; auto classifies tools, plans and answers. por_first 先规划；auto 区分工具、计划和答案。"""

from dataclasses import dataclass
from typing import Any

from axc_agent_engine.plugins.general.reasoning.por.planning.planner import Plan
from axc_agent_engine.plugins.general.reasoning.por.planning.planning_service import PlanningService


@dataclass(frozen=True)
class RoutingDecision:
	"""Routing decision for a single model response. 单轮 LLM 输出后的运行时路由决策。"""

	action: str  # English: allowed values are final_answer | tool_calls | por_plan. 中文：可选值为 final_answer | tool_calls | por_plan。
	plan: Plan | None = None


class TransactionRouter:
	"""Select ReAct or POR for the response. 根据路由策略决定进入 ReAct 还是 POR。"""

	def __init__(self, mode: str = "auto") -> None:
		self._mode = mode

	@property
	def mode(self) -> str:
		return self._mode

	def route(self, message: dict[str, Any]) -> RoutingDecision:
		"""Classify a normalized assistant message. 把标准化 assistant message 分类成运行时 action。"""
		tool_calls = message.get("tool_calls", []) or []
		# English: Explicit tool requests always belong to ReAct; 中文：显式工具请求始终归属 ReAct。
		# English: Plan-like companion text must not trigger POR; 中文：伴随的类计划文本不得触发 POR。
		if tool_calls:
			return RoutingDecision(action="tool_calls")
		plan = PlanningService.detect_plan(message)
		return RoutingDecision(action="por_plan", plan=plan) if plan else RoutingDecision(action="final_answer")

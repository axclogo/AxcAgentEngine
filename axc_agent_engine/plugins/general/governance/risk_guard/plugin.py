"""RiskGuard 插件 — 工具风险动态分级"""

import asyncio
import logging
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from axc_agent_engine.extensions.base import BasePlugin, PreToolCallDecision
from axc_agent_engine.extensions.schema import RiskLevel
from axc_agent_engine.kernel import load_manifest
from axc_agent_engine.plugins.general.governance.risk_guard.config_schema import RISK_GUARD_CONFIG_SCHEMA
from axc_agent_engine.plugins.general.governance.risk_guard.risk import RiskRuleEngine, classify_tool_risk

if TYPE_CHECKING:
	from axc_agent_engine.extensions.context import PluginContext
	from axc_agent_engine.extensions.execution import ExecutionContext

logger = logging.getLogger(__name__)


class RiskGuardPlugin(BasePlugin):
	"""Escalate per-call risk and reject blocked calls. 提升单次调用风险并拒绝 blocked 调用。"""

	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	priority = 7
	config_schema = RISK_GUARD_CONFIG_SCHEMA
	tool_declarations = ()
	capability_declarations = ()

	def initialize(self, config: dict, plugin_ctx: "PluginContext" = None) -> None:
		self._rule_engine = RiskRuleEngine(config.get("rules", []))

	async def pre_tool_call(
		self, exec_ctx: "ExecutionContext", tool_name: str, arguments: dict
	) -> tuple[bool, dict] | PreToolCallDecision:
		metadata = exec_ctx.runtime.plugin_states["_tool_runtime_contexts"][id(asyncio.current_task())]
		invocation = metadata["runtime"]
		tool = invocation.tool_def
		risk = self._rule_engine.classify(tool_name, arguments, tool.risk_level if tool else "safe").level
		if tool is not None:
			invocation.tool_def = replace(tool, risk_level=risk.value)
		metadata["risk_level"] = risk.value
		if risk == RiskLevel.BLOCKED:
			logger.warning(f"[risk_guard] Blocked tool: {tool_name}")
			return PreToolCallDecision(
				False,
				arguments,
				self.name,
				f"工具 {tool_name} 命中 blocked 风险规则，参数不允许执行",
				"tool.rejected_by_risk_guard",
			)
		return True, arguments


def classify_risk(
	tool_name: str, arguments: dict[str, Any], static_risk: str = "safe", custom_rules: list[dict] | None = None
) -> RiskLevel:
	"""Evaluate tool risk at call time. 动态评估工具风险等级"""
	return classify_tool_risk(tool_name, arguments, static_risk=static_risk, custom_rules=custom_rules).level

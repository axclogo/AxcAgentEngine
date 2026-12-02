"""Risk policy wrapper for sandbox command execution. 对沙箱命令执行应用风险控制。"""

from __future__ import annotations

from typing import cast

from axc_agent_engine.adapters.commands.local import LocalSubprocessExecutor
from axc_agent_engine.extensions.commands import CommandExecutor, CommandPolicy, CommandResult, CommandSpec
from axc_agent_engine.extensions.schema import RiskLevel
from axc_agent_engine.plugins.general.governance.risk_guard.risk import RISK_LEVELS, RiskAssessment, check_shell_command


class DefaultCommandPolicy:
	"""Dynamic shell risk policy for command executors. 命令执行器使用的动态 shell 风险策略。"""

	def __init__(self, max_risk: RiskLevel = RiskLevel.MODERATE, allow_shell: bool = True) -> None:
		self.max_risk = max_risk
		self.allow_shell = allow_shell

	def assess(self, spec: CommandSpec) -> RiskAssessment:
		command = cast(str, spec.command) if spec.use_shell else " ".join(spec.argv)
		if spec.use_shell and not self.allow_shell:
			return RiskAssessment(RiskLevel.BLOCKED, "shell execution disabled", allowed=False)
		assessment = check_shell_command(command)
		if RISK_LEVELS[assessment.level] > RISK_LEVELS[self.max_risk]:
			return RiskAssessment(
				RiskLevel.BLOCKED,
				assessment.reason or f"risk {assessment.level} exceeds policy {self.max_risk}",
				assessment.matched_rule,
				allowed=False,
			)
		return assessment


class PolicyCommandExecutor:
	"""CommandExecutor wrapper that enforces a CommandPolicy before execution. 执行前应用命令策略的执行器包装器。"""

	def __init__(self, inner: CommandExecutor | None = None, policy: CommandPolicy | None = None) -> None:
		self.inner = LocalSubprocessExecutor() if inner is None else inner
		self.policy = DefaultCommandPolicy() if policy is None else policy

	async def run(self, spec: CommandSpec) -> CommandResult:
		assessment = self.policy.assess(spec)
		if not assessment.allowed:
			return CommandResult(exit_code=126, stderr=f"Command blocked: {assessment.reason}")
		return await self.inner.run(spec)

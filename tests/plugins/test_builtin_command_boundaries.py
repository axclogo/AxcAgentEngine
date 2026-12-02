"""Command resources and risk providers are explicit. 命令资源与风险提供者必须显式注入。"""

import pytest

from axc_agent_engine.extensions.commands import CommandResult
from axc_agent_engine.extensions.execution import ExecutionContext, ExecutionServices
from axc_agent_engine.extensions.risk import SHELL_RISK_CLASSIFIER, RiskAssessment
from axc_agent_engine.extensions.schema import RiskLevel
from axc_agent_engine.kernel import Scope
from axc_agent_engine.plugins.general.integration.builtin_tools.command_tools import (
	BuiltinCommandTools,
	get_command_executor,
)


def risk_context(classifier):
	scope = Scope()
	scope.provide(SHELL_RISK_CLASSIFIER, classifier)
	return ExecutionContext(services=ExecutionServices(capabilities=scope))


@pytest.mark.parametrize("executor", [None, object(), "local"])
def test_missing_or_invalid_executor_fails_without_default(executor):
	with pytest.raises((TypeError, ValueError), match="configured CommandExecutor"):
		get_command_executor({"command_executor": executor})


@pytest.mark.parametrize(
	"name,args",
	[
		("python_exec", {"code": "print(1)"}),
		("pip_install", {"package": "example"}),
		("grep", {"pattern": "text"}),
		("shell", {"command": "echo x"}),
	],
)
async def test_missing_executor_prevents_filesystem_or_command_effects(tmp_path, name, args):
	ctx = {"workspace": str(tmp_path), "exec_ctx": risk_context(lambda _: RiskAssessment(RiskLevel.SAFE))}
	with pytest.raises(ValueError, match="configured CommandExecutor"):
		await getattr(BuiltinCommandTools(), name)(args, ctx)
	assert list(tmp_path.iterdir()) == []


async def test_shell_requires_explicit_risk_service(tmp_path):
	with pytest.raises(ValueError, match="risk classifier"):
		await BuiltinCommandTools().shell({"command": "echo x"}, {"workspace": str(tmp_path)})
	ctx = ExecutionContext(services=ExecutionServices(capabilities=Scope()))
	with pytest.raises(LookupError, match="Missing service"):
		await BuiltinCommandTools().shell({"command": "echo x"}, {"workspace": str(tmp_path), "exec_ctx": ctx})


async def test_replacement_risk_provider_blocks_before_executor_selection(tmp_path):
	seen = []

	def block(command):
		seen.append(command)
		return RiskAssessment(RiskLevel.BLOCKED, reason="custom authority", allowed=False)

	ctx = {"workspace": str(tmp_path), "exec_ctx": risk_context(block)}
	result = await BuiltinCommandTools().shell({"command": "echo normal"}, ctx)
	assert result.is_error and "custom authority" in result.content
	assert seen == ["echo normal"]


async def test_false_valued_python_executor_is_preserved(tmp_path):
	class HostExecutor:
		def __bool__(self):
			return False

		async def run(self, spec):
			return CommandResult(0, stdout="chosen host")

	result = await BuiltinCommandTools().python_exec(
		{"code": "raise AssertionError('must not run locally')"},
		{"workspace": str(tmp_path), "command_executor": HostExecutor()},
	)
	assert not result.is_error
	assert result.content["stdout"] == "chosen host"

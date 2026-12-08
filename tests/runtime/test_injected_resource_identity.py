"""False-valued resources retain host authority and ownership. 布尔值为假的资源仍保留宿主权限与归属。"""

from unittest.mock import AsyncMock

from axc_agent_engine.adapters.commands.policy import PolicyCommandExecutor
from axc_agent_engine.adapters.commands.provider import LocalSandboxProvider
from axc_agent_engine.extensions.commands import CommandResult, CommandSpec
from axc_agent_engine.extensions.execution import ExecutionContext, ExecutionServices
from axc_agent_engine.extensions.policy import PolicyDecision
from axc_agent_engine.extensions.schema import RiskLevel
from axc_agent_engine.extensions.tool_call import ToolCallRuntime
from axc_agent_engine.host import WorkspaceCommandExecutor
from axc_agent_engine.plugins.general.governance.risk_guard.risk import RiskAssessment
from axc_agent_engine.plugins.runtime.tool_runtime.tools.policy import evaluate_tool_policy
from tests.tooling import declared_tool


class DenyPolicy:
	def __bool__(self):
		return False

	def assess(self, spec):
		return RiskAssessment(RiskLevel.BLOCKED, "host denies", allowed=False)

	def evaluate(self, request):
		return PolicyDecision(False, reason="host denies")


async def test_falsey_command_policy_cannot_be_replaced_with_default_allow(tmp_path):
	inner = AsyncMock()
	wrapped = PolicyCommandExecutor(inner, DenyPolicy())
	assert (await wrapped.run(CommandSpec(argv=["echo", "safe"]))).exit_code == 126
	inner.run.assert_not_called()
	provider = LocalSandboxProvider(str(tmp_path), policy=DenyPolicy())
	assert (await provider.command_executor().run(CommandSpec(argv=["echo", "safe"]))).exit_code == 126


async def test_workspace_wrapper_keeps_falsey_host_executor(tmp_path):
	class Executor:
		def __bool__(self):
			return False

		async def run(self, spec):
			return CommandResult(0, "host result")

	executor = Executor()
	for wrapped in (WorkspaceCommandExecutor(str(tmp_path), inner=executor), PolicyCommandExecutor(executor)):
		assert (await wrapped.run(CommandSpec(argv=["echo", "local result"]))).stdout == "host result"


def test_falsey_tool_policy_cannot_be_replaced_with_capability_default():
	ctx = ExecutionContext(services=ExecutionServices(policy_evaluator=DenyPolicy()))
	runtime = ToolCallRuntime("test", {}, "call", "agent", "session", declared_tool(name="test", display_name="测试"))
	decision = evaluate_tool_policy(ctx, runtime)
	assert not decision.allowed and decision.reason == "host denies"


async def test_falsey_boundary_store_is_used_for_compaction_persistence():
	from axc_agent_engine.adapters.storage.in_memory import InMemoryKVStore
	from axc_agent_engine.extensions.context import PluginContext
	from axc_agent_engine.plugins.general.context.compress.plugin import CompressPlugin

	class Store(InMemoryKVStore):
		def __bool__(self):
			return False

	store = Store()
	plugin = CompressPlugin()
	plugin.initialize({}, PluginContext(kv_store=store))
	ctx = ExecutionContext()
	ctx.state.metadata.update(agent_name="agent", session_id="session")
	await plugin.on_round_end(ctx, "question", "answer", [])
	assert await store.list_keys()

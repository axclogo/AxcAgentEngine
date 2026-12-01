"""False-valued resources retain host authority and ownership. 布尔值为假的资源仍保留宿主权限与归属。"""

from unittest.mock import AsyncMock

from axc_agent_engine.core.context import ExecutionContext, ExecutionServices
from axc_agent_engine.core.schema import RiskLevel, ToolDefinition
from axc_agent_engine.runtime.policy import PolicyDecision
from axc_agent_engine.runtime.risk import RiskAssessment
from axc_agent_engine.runtime.sandbox_models import CommandResult, CommandSpec
from axc_agent_engine.runtime.sandbox_policy import PolicyCommandExecutor
from axc_agent_engine.runtime.sandbox_provider import LocalSandboxProvider
from axc_agent_engine.runtime.sandbox_workspace import WorkspaceCommandExecutor
from axc_agent_engine.tools.policy import evaluate_tool_policy
from axc_agent_engine.tools.runtime import ToolCallRuntime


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
	runtime = ToolCallRuntime("test", {}, "call", "agent", "session", ToolDefinition(name="test", display_name="测试"))
	decision = evaluate_tool_policy(ctx, runtime)
	assert not decision.allowed and decision.reason == "host denies"


async def test_falsey_boundary_store_is_used_for_compaction_persistence():
	from axc_agent_engine.plugins.builtin.compress.plugin import CompressPlugin
	from axc_agent_engine.plugins.context import PluginContext
	from axc_agent_engine.storage.in_memory import InMemoryKVStore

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

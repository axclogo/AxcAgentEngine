"""Reject malformed protocol and configured-resource failures. 拒绝损坏协议与已配置资源的失败。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from axc_agent_engine.adapters.llm.client import OpenAIClient
from axc_agent_engine.adapters.llm.config import LLMConfig
from axc_agent_engine.adapters.storage.in_memory import InMemoryKVStore
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.errors import (
	ProviderContractError,
	StateConflictError,
)
from axc_agent_engine.extensions.execution import ExecutionContext, ExecutionServices
from axc_agent_engine.plugins.general.context.compress.context.boundary import KVCompressionBoundaryStore
from axc_agent_engine.plugins.runtime.agent_runtime.plugin_manager import PluginManager
from axc_agent_engine.plugins.runtime.model_runtime.caller import LLMCaller
from axc_agent_engine.plugins.runtime.tool_runtime.tools.registry import ToolRegistry
from axc_agent_engine.sidecar.multi_agent import ConsensusStop, SessionMode, SharedContext
from axc_agent_engine.sidecar.multi_agent.modes import ModeRuntime, build_stop_condition_for_mode
from axc_agent_engine.sidecar.multi_agent.persona import generate_persona
from axc_agent_engine.sidecar.multi_agent.session import SocialFeedBuilder
from tests.host import host_executor
from tests.llm.test_stream_error_body import UnreadBody
from tests.manifests import behavior_manifest
from tests.tool_host import host_tool_calls as execute_tool_calls
from tests.tooling import declared_tool


class ScopedPlugin(BasePlugin):
	category = "capability"
	manifest = behavior_manifest("scoped")
	requires_persisted_scope = True

	def fork_scope(self, scope: str | None, source: dict, target: dict, state: dict | None) -> str | None:
		return scope


@pytest.mark.parametrize("forked", [False, True])
def test_missing_required_scope_rejected_on_all_resume_paths(forked: bool) -> None:
	manager = PluginManager([ScopedPlugin()])
	executor = host_executor(LLMCaller(SimpleNamespace(), None, manager), ToolRegistry(), manager, ExecutionContext())
	snapshot = {"system_prompt": "", "strategy": "react", "state_version": 1, "plugin_scopes": {}}
	if forked:
		snapshot["forked_from"] = {"run_id": "source"}
	with pytest.raises(StateConflictError, match="required plugin scope"):
		executor.load_resume_snapshot("branch", snapshot)


@pytest.mark.parametrize("drop_scope", [False, True])
def test_fork_cannot_create_or_drop_required_scope(drop_scope: bool, monkeypatch) -> None:
	plugin = ScopedPlugin()
	if drop_scope:
		monkeypatch.setattr(plugin, "fork_scope", lambda *args: None)
	scopes = {"scoped": "source-scope"} if drop_scope else {}
	with pytest.raises(StateConflictError, match="required plugin scope"):
		PluginManager([plugin]).fork_scopes(scopes, {}, {}, None)


async def test_malformed_sse_stops_instead_of_delivering_later_success() -> None:
	body = UnreadBody(b'data: invalid-json\n\ndata: {"choices":[{"delta":{"content":"fake success"}}]}\n\n')
	client = OpenAIClient(LLMConfig(base_url="https://test.local", api_key="test", model="test"))
	client._client = httpx.AsyncClient(
		base_url="https://test.local", transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=body))
	)
	try:
		with pytest.raises(ProviderContractError, match="Invalid JSON"):
			_ = [chunk async for chunk in client.stream([])]
		assert body.closed
	finally:
		await client.close()


async def test_configured_audit_failure_prevents_tool_execution() -> None:
	execute = AsyncMock()
	registry = ToolRegistry()
	registry.register(declared_tool(name="write", display_name="写入", description="write", execute=execute))
	sink = SimpleNamespace(record=AsyncMock(side_effect=OSError("audit storage unavailable")))
	ctx = ExecutionContext(services=ExecutionServices(audit_sink=sink))
	with pytest.raises(OSError, match="audit storage unavailable"):
		await execute_tool_calls([{"name": "write", "arguments": {}, "id": "call"}], registry, PluginManager([]), ctx)
	execute.assert_not_awaited()


async def test_persona_provider_error_is_not_replaced_with_role_hint() -> None:
	model = SimpleNamespace(chat=AsyncMock(side_effect=OSError("provider unavailable")))
	with pytest.raises(OSError, match="provider unavailable"):
		await generate_persona("topic", "invented fallback role", model)


@pytest.mark.parametrize("mode", [SessionMode.DEBATE, SessionMode.BACKCAST, SessionMode.RETROSPECTIVE])
def test_semantic_stop_requires_explicit_utility_model(mode: SessionMode) -> None:
	with pytest.raises(ValueError, match="requires utility_model"):
		build_stop_condition_for_mode(mode, ModeRuntime(agents=[object(), object()]))


@pytest.mark.parametrize(
	"options", [{}, {"llm_client": object(), "check_interval": 0}, {"llm_client": object(), "max_rounds": 0}]
)
def test_invalid_llm_stop_configuration_fails_at_construction(options: dict) -> None:
	with pytest.raises(ValueError, match="requires a model"):
		ConsensusStop(**options)


@pytest.mark.parametrize("content", ["plain text", "[]", '"string"'])
def test_social_feed_does_not_invent_posts_for_invalid_actions(content: str) -> None:
	ctx = SharedContext()
	ctx.add_message("author", content, 0)
	with pytest.raises((ValueError, TypeError)):
		SocialFeedBuilder().update(ctx, 0)
	assert ctx.artifacts["feed"] == []


async def test_compression_scope_mismatch_is_not_silently_treated_as_missing() -> None:
	store = InMemoryKVStore()
	await store.set_value("v2:compress:boundary:agent:session", {"agent_name": "other", "session_id": "session"})
	with pytest.raises(ValueError, match="another agent"):
		await KVCompressionBoundaryStore(store).load("agent", "session")


@pytest.mark.parametrize("name", ["react", "por"])
@pytest.mark.parametrize("missing", ["strategy", "state_version"])
def test_official_strategies_do_not_infer_missing_checkpoint_identity(name: str, missing: str) -> None:
	from axc_agent_engine.plugins.general.reasoning.por.plugin import PORPlugin
	from axc_agent_engine.plugins.general.reasoning.react.plugin import ReActPlugin

	strategy = ReActPlugin() if name == "react" else PORPlugin()
	snapshot = {"system_prompt": "", "strategy": name, "state_version": 1, "strategy_state": None}
	del snapshot[missing]
	with pytest.raises(ValueError, match="unnamed checkpoint|state_version"):
		strategy.restore_state(snapshot)


async def test_generated_persona_without_role_is_rejected() -> None:
	from axc_agent_engine.extensions.schema import LLMMessage, LLMResponse

	model = SimpleNamespace(chat=AsyncMock(return_value=LLMResponse(message=LLMMessage(content="unstructured answer"))))
	with pytest.raises(ValueError, match="requires a role"):
		await generate_persona("topic", "role hint", model)


async def test_mcp_close_errors_remain_visible_and_keep_failed_connection_handles():
	from types import SimpleNamespace
	from unittest.mock import AsyncMock

	from axc_agent_engine.extensions.context import PluginContext
	from axc_agent_engine.host import MCPPlugin

	plugin = MCPPlugin()
	plugin.initialize({"servers": [{"name": "failed"}]}, PluginContext())
	failed = SimpleNamespace(close=AsyncMock(side_effect=RuntimeError("close failed")))
	succeeded = SimpleNamespace(close=AsyncMock())
	plugin._connections = {"failed": failed, "succeeded": succeeded}
	with pytest.raises(ExceptionGroup, match="failed to close"):
		await plugin.close()
	assert plugin._connections == {"failed": failed}
	succeeded.close.assert_awaited_once()
	with pytest.raises(RuntimeError, match="cleanup is incomplete"):
		await plugin.on_execution_start(None)
	failed.close.side_effect = None
	await plugin.close()
	assert plugin._connections == {}

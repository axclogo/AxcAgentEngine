"""Preserve configured boundaries and real tool outcomes. 保留配置边界和真实工具结果。"""

import io
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from axc_agent_engine.extensions.commands import CommandResult
from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.extensions.risk import RiskAssessment
from axc_agent_engine.extensions.schema import RiskLevel
from axc_agent_engine.host import BuiltinToolsPlugin, HooksPlugin, SkillPlugin
from axc_agent_engine.plugins.general.development.app_runtime.static_server import StaticHandler
from axc_agent_engine.plugins.general.integration.builtin_tools.command_tools import BuiltinCommandTools
from axc_agent_engine.plugins.general.integration.builtin_tools.http_tools import BuiltinHttpTools
from axc_agent_engine.plugins.general.integration.mcp._support.normalization import normalize_call_result
from tests.plugins.test_builtin_command_boundaries import risk_context


@pytest.mark.parametrize("event", ["on_error", "on_plan_created", "on_step_completed"])
async def test_event_condition_prevents_notification(event):
	payloads = []
	plugin = HooksPlugin()
	plugin.initialize(
		{
			"rules": [
				{
					"event": event,
					"condition": "False",
					"action": "notify",
					"params": {"callback": payloads.append},
				}
			]
		},
		None,
	)
	await getattr(plugin, event)(None, RuntimeError("error") if event == "on_error" else {"step": 1})
	assert payloads == []
	plugin.initialize(
		{
			"rules": [
				{
					"event": event,
					"condition": f"event == '{event}'",
					"action": "notify",
					"params": {"callback": payloads.append},
				}
			]
		},
		None,
	)
	await getattr(plugin, event)(None, RuntimeError("error") if event == "on_error" else {"step": 1})
	assert payloads[0]["event"] == event


def test_filter_empty_allowlist_removes_all_tools():
	plugin = HooksPlugin()
	plugin.initialize({"rules": [{"event": "pre_llm_call", "action": "filter_tools", "params": {"allowed": []}}]}, None)
	assert plugin.pre_llm_call(None, [], [{"function": {"name": "write"}}]) == ([], [])


@pytest.mark.parametrize("name", ["file_list", "file_tree"])
async def test_workspace_listing_rejects_external_symlink(tmp_path, name):
	workspace = tmp_path / "workspace"
	workspace.mkdir()
	outside = tmp_path / "outside"
	outside.mkdir()
	(outside / "private.txt").write_text("private")
	(workspace / "linked").symlink_to(outside, target_is_directory=True)
	plugin = BuiltinToolsPlugin()
	plugin.initialize({"load": [name]})
	result = await plugin.get_tools()[0].execute({"path": "."}, {"workspace": str(workspace)})
	assert result.is_error and "outside workspace" in result.content
	assert "private.txt" not in result.content


def test_static_directory_index_cannot_follow_external_symlink(tmp_path):
	root = tmp_path / "web"
	root.mkdir()
	outside = tmp_path / "private.html"
	outside.write_text("private")
	(root / "index.html").symlink_to(outside)
	handler = object.__new__(StaticHandler)
	handler.server = SimpleNamespace(source_root=root)
	handler.path = "/"
	statuses = []
	handler.send_error = statuses.append
	handler._serve(True)
	assert statuses == [404]


def test_static_file_truncation_raises_instead_of_spinning(tmp_path, monkeypatch):
	path = tmp_path / "index.html"
	path.write_text("content")
	handler = object.__new__(StaticHandler)
	handler.server = SimpleNamespace(source_root=tmp_path)
	handler.path, handler.headers, handler.wfile = "/", {}, io.BytesIO()
	handler.send_response = lambda status: None
	handler.send_header = lambda name, value: None
	handler.end_headers = lambda: None
	monkeypatch.setattr(type(path), "open", lambda *args, **kwargs: io.BytesIO())
	with pytest.raises(EOFError, match="changed"):
		handler._serve(True)


def test_mcp_mixed_and_structured_results_are_not_discarded():
	blocks = [{"type": "text", "text": "image follows"}, {"type": "image", "data": "base64", "mimeType": "image/png"}]
	assert normalize_call_result({"content": blocks}) == blocks
	result = {"content": [{"type": "text", "text": "summary"}], "structuredContent": {"count": 2}}
	assert normalize_call_result(result) == result


@pytest.mark.parametrize("exit_code,timed_out", [(1, False), (0, True), (0, False)])
async def test_skill_tool_marks_failed_and_timed_out_commands(tmp_path, exit_code, timed_out):
	scripts = tmp_path / "scripts"
	scripts.mkdir()
	(scripts / "run.py").write_text("pass")
	plugin = SkillPlugin()
	plugin.initialize({}, PluginContext(resources={"skill.catalog": [{"name": "demo", "scripts_path": str(scripts)}]}))
	executor = SimpleNamespace(
		run=AsyncMock(return_value=CommandResult(exit_code, timed_out=timed_out, stderr="detail"))
	)
	tool = next(tool for tool in plugin.get_tools() if tool.name == "run_skill_script")
	result = await tool.execute({"skill_name": "demo", "script_name": "run.py"}, {"command_executor": executor})
	assert result.is_error == (exit_code != 0 or timed_out)
	assert result.content["stderr"] == "detail"


@pytest.mark.parametrize(
	"name,args", [("shell", {"command": "bad"}), ("python_exec", {"code": "bad"}), ("pip_install", {"package": "bad"})]
)
@pytest.mark.parametrize("exit_code,timed_out", [(1, False), (0, True), (0, False)])
async def test_builtin_commands_mark_actual_outcome(name, args, exit_code, timed_out):
	executor = SimpleNamespace(run=AsyncMock(return_value=CommandResult(exit_code, timed_out=timed_out)))
	ctx = risk_context(lambda _: RiskAssessment(RiskLevel.SAFE))
	try:
		result = await getattr(BuiltinCommandTools(), name)(
			args,
			{
				"command_executor": executor,
				"allow_unsafe_workspace": True,
				"exec_ctx": ctx,
			},
		)
		assert result.is_error == (exit_code != 0 or timed_out)
	finally:
		await ctx.services.capabilities.close()


@pytest.mark.parametrize("body", [False, 0, [], {}, ""])
async def test_http_preserves_falsy_json_body(body):
	client = AsyncMock()
	client.request.return_value = SimpleNamespace(text="ok", status_code=200, headers={})
	manager = AsyncMock()
	manager.__aenter__.return_value = client
	module = SimpleNamespace(AsyncClient=lambda **kwargs: manager, HTTPError=RuntimeError)
	policy = SimpleNamespace(validate_url=AsyncMock(return_value=None))
	result = await BuiltinHttpTools(module, policy).request({"url": "https://example.com", "body": body}, {})
	assert not result.is_error
	assert client.request.call_args.kwargs["json"] == body


@pytest.mark.parametrize("content,externalized", [("中文中文", False), ("中文中文中", True)])
async def test_skill_content_threshold_counts_characters(content, externalized):
	from axc_agent_engine.adapters.storage.artifact_store import InMemoryArtifactStore

	plugin = SkillPlugin()
	plugin.initialize(
		{"max_skill_content_chars": 4},
		PluginContext(resources={"skill.catalog": [{"name": "demo", "content": content}]}),
	)
	store = InMemoryArtifactStore()
	tool = next(tool for tool in plugin.get_tools() if tool.name == "load_skill")
	result = await tool.execute({"skill_name": "demo"}, {"artifact_store": store})
	assert bool(result.artifacts) == externalized
	if not externalized:
		assert result.content["content"] == content


async def test_host_hooks_filter_empty_allowlist_before_model_call(tmp_path):
	from axc_agent_engine.host import AgentModels, PluginRegistry, ReActPlugin, create_host
	from tests.docs.models import ScriptedModel

	registry = PluginRegistry()
	registry.register_plugins((ReActPlugin, HooksPlugin, BuiltinToolsPlugin))
	path = tmp_path / "agent.yaml"
	path.write_text("""name: audited
runtime: {strategy: react}
plugins:
  react: {enabled: true}
  builtin_tools: {enabled: true}
  hooks:
    enabled: true
    rules:
      - event: pre_llm_call
        action: filter_tools
        params: {allowed: []}
""")
	model = ScriptedModel(["done"])
	host = create_host(plugin_registry=registry)
	try:
		agent = await host.load_agent_template(str(path)).instantiate(models=AgentModels(default=model))
		await agent.run("hello")
		assert not model.requests[0][1]
	finally:
		await host.close()
	assert not model.closed


async def test_hooks_wait_for_async_notification_and_propagate_failure():
	callback = AsyncMock(side_effect=RuntimeError("notification failed"))
	plugin = HooksPlugin()
	plugin.initialize({"rules": [{"event": "on_error", "action": "notify", "params": {"callback": callback}}]}, None)
	with pytest.raises(RuntimeError, match="notification failed"):
		await plugin.on_error(None, ValueError("original"))
	callback.assert_awaited_once_with({"event": "on_error", "error": "original"})


async def test_http_artifact_storage_failure_propagates(monkeypatch):
	monkeypatch.setattr(
		"axc_agent_engine.plugins.general.integration.builtin_tools.http_tools.HTTP_RESULT_EXTERNALIZE_BYTES", 1
	)
	client = AsyncMock()
	client.request.return_value = SimpleNamespace(text="中文", status_code=200, headers={})
	manager = AsyncMock()
	manager.__aenter__.return_value = client
	module = SimpleNamespace(AsyncClient=lambda **kwargs: manager, HTTPError=RuntimeError)
	policy = SimpleNamespace(validate_url=AsyncMock(return_value=None))
	store = SimpleNamespace(write_text=AsyncMock(side_effect=OSError("store down")))
	with pytest.raises(OSError, match="store down"):
		await BuiltinHttpTools(module, policy).request({"url": "https://example.com"}, {"artifact_store": store})


async def test_host_command_resource_failure_aborts_and_can_recover(tmp_path):
	from axc_agent_engine.host import AgentModels, HostServices, PluginRegistry, ProviderError, ReActPlugin, create_host
	from tests.docs.models import ScriptedModel, tool

	executor = SimpleNamespace(run=AsyncMock(side_effect=RuntimeError("executor down")), close=AsyncMock())
	registry = PluginRegistry()
	registry.register_plugins((ReActPlugin, BuiltinToolsPlugin))
	path = tmp_path / "agent.yaml"
	path.write_text(f"""name: command-audit
runtime:
  workspace: {tmp_path}
  allowed_capabilities: [shell]
plugins:
  react: {{enabled: true}}
  builtin_tools: {{enabled: true, load: [shell]}}
""")
	model = ScriptedModel([[tool("shell", {"command": "echo ready"})], "recovered"])
	host = create_host(plugin_registry=registry, services=HostServices(command_executor=executor))
	try:
		agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
		with pytest.raises(ProviderError, match="executor down"):
			await agent.run("run command")
		assert len(model.requests) == 1
		executor.run.side_effect = None
		executor.run.return_value = CommandResult(0, stdout="ready")
		retry_model = ScriptedModel([[tool("shell", {"command": "echo ready"})], "recovered"])
		await host.unload_agent("command-audit")
		retry_agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=retry_model))
		assert await retry_agent.run("run command") == "recovered"
		assert executor.run.await_count == 2
	finally:
		await host.close()
	executor.close.assert_not_awaited()
	assert not model.closed and not retry_model.closed

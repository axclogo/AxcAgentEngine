"""Public manual tool calls share policy, audit, timeout, and cancellation. 公开手动调用共享策略、审计、超时与取消。"""

import asyncio
import os
import shlex
import sys
import time
from copy import deepcopy

import pytest

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.policy import CapabilityPolicyEvaluator
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.host import (
	AgentModels,
	BuiltinToolsPlugin,
	ConcurrencyConfig,
	ExecutionTimeoutError,
	HostServices,
	HumanInTheLoopPlugin,
	InMemoryAuditSink,
	InteractionChannel,
	InvalidArgumentError,
	PluginRegistry,
	PORPlugin,
	ReActPlugin,
	ToolCallError,
	ToolCallOptions,
	ToolCallResult,
	WorkspaceCommandExecutor,
	create_host,
)
from tests.manifests import behavior_manifest


class NoModel:
	model = "manual-call-forbidden-model"
	tool_name_mapping = None

	async def chat(self, messages, *, context=None, **kwargs):
		raise AssertionError("Manual tool calls must not invoke the model")


class BlockingCommandExecutor:
	def __init__(self):
		self.started = asyncio.Event()
		self.closed = asyncio.Event()
		self.calls = 0

	async def run(self, spec):
		self.calls += 1
		self.started.set()
		try:
			await asyncio.Event().wait()
		except asyncio.CancelledError:
			self.closed.set()
			raise


class UncooperativeCommandExecutor:
	def __init__(self):
		self.started = asyncio.Event()
		self.release = asyncio.Event()
		self.closed = asyncio.Event()

	async def run(self, spec):
		self.started.set()
		try:
			await asyncio.Event().wait()
		except asyncio.CancelledError:
			while not self.release.is_set():
				try:
					await self.release.wait()
				except asyncio.CancelledError:
					continue
		finally:
			self.closed.set()


async def compose_agent(
	tmp_path,
	*,
	capabilities=(),
	command_executor=None,
	audit=None,
	strategy="react",
	workspace=None,
	concurrency=None,
	session_concurrency=0,
):
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, PORPlugin, BuiltinToolsPlugin])
	services = HostServices(command_executor=command_executor, audit_sink=audit)
	host = create_host(plugin_registry=registry, services=services, concurrency=concurrency)
	path = tmp_path / "manual.yaml"
	runtime = "strategy: " + strategy + ", allowed_capabilities: [" + ", ".join(capabilities) + "]"
	if workspace is not None:
		runtime += f", workspace: {workspace}"
	if session_concurrency:
		runtime += f", concurrency: {{max_session_concurrent_runs: {session_concurrency}}}"
	path.write_text(
		"name: manual\n"
		f"runtime: {{{runtime}}}\n"
		"plugins:\n"
		f"  {strategy}: {{enabled: true}}\n"
		"  builtin_tools: {enabled: true, load: [get_time, file_read, shell]}\n"
	)
	agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=NoModel()))
	return host, agent


async def test_agent_manual_call_skips_model_and_records_human_audit(tmp_path):
	audit = InMemoryAuditSink()
	host, agent = await compose_agent(tmp_path, audit=audit)
	try:
		result = await agent.call_tool(
			"get_time",
			{},
			options=ToolCallOptions(run_id="manual-success", metadata={"tenant_id": "local", "user_id": "tester"}),
		)
		assert isinstance(result, ToolCallResult)
		assert result.success and result.error is None and result.run_id == "manual-success"
		assert agent.tools.get_tool("get_time").plugin_name == "builtin_tools"
		assert result.content is not None and result.duration_ms >= 0
		assert result.to_dict()["run_id"] == "manual-success"
		events = await audit.list_events()
		assert [event.type for event in events] == ["tool_call_started", "tool_call_completed"]
		assert all(event.actor == "human" and event.metadata["initiator"] == "human" for event in events)
	finally:
		await host.close()


async def test_agent_tool_inspection_returns_detached_declarations(tmp_path):
	host, agent = await compose_agent(tmp_path)
	try:
		first = agent.tools.get_tool("get_time").declaration
		before = deepcopy(first.parameters)
		first.parameters["properties"]["injected"] = {"type": "string"}
		assert agent.tools.get_tool("get_time").declaration.parameters == before
	finally:
		await host.close()


async def test_agent_manual_call_works_on_non_react_strategy(tmp_path):
	host, agent = await compose_agent(tmp_path, strategy="por")
	try:
		result = await agent.call_tool("get_time", {})
		assert result.success and agent.strategy_name == "por"
	finally:
		await host.close()


async def test_agent_manual_call_returns_validation_and_capability_errors(tmp_path):
	host, agent = await compose_agent(tmp_path, capabilities=("shell",))
	try:
		invalid = await agent.call_tool("shell", {})
		assert not invalid.success and isinstance(invalid.error, ToolCallError)
		assert invalid.error.code == "tool.invalid_arguments"
		denied = await agent.call_tool("file_read", {"path": "missing.txt"})
		assert not denied.success and denied.error.code == "policy.capability_not_allowed"
	finally:
		await host.close()


async def test_agent_manual_call_uses_normal_approval_and_bypasses_self_check(tmp_path):
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, BuiltinToolsPlugin, HumanInTheLoopPlugin])
	host = create_host(plugin_registry=registry)
	path = tmp_path / "approval.yaml"
	path.write_text(
		"name: approval\n"
		"runtime: {strategy: react, allowed_capabilities: [file_read]}\n"
		"plugins:\n"
		"  react: {enabled: true}\n"
		"  builtin_tools: {enabled: true, load: [file_read]}\n"
		"  human_in_the_loop:\n"
		"    enabled: true\n"
		"    risk_threshold: safe\n"
		"    self_check: {enabled: true, guideline: Should not run for a human call.}\n"
	)
	try:
		agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=NoModel()))
		channel = InteractionChannel()
		pending = asyncio.create_task(
			agent.call_tool("file_read", {"path": "missing.txt"}, options=ToolCallOptions(interaction_channel=channel))
		)
		request = await asyncio.wait_for(anext(channel), 1)
		assert request["type"] == "approval_request" and request["self_checked"] is False
		channel.reply_to_request(request["request_id"], reply={"approved": False, "decision_source": "human"})
		result = await asyncio.wait_for(pending, 1)
		assert not result.success and result.error.code == "tool.rejected_by_human_in_the_loop"
	finally:
		await host.close()


async def test_host_manual_call_accepts_only_standalone_tools(tmp_path):
	registry = PluginRegistry()
	registry.register_plugin(BuiltinToolsPlugin)
	host = create_host(plugin_registry=registry)
	try:
		result = await host.call_tool(
			"builtin_tools", "get_time", {}, config={"load": ["get_time"]}, workspace=str(tmp_path)
		)
		assert result.success and result.content is not None
		with pytest.raises(InvalidArgumentError, match="requires an Agent"):
			await host.call_tool("builtin_tools", "tool_search", {"query": "time"}, config={}, workspace=str(tmp_path))
	finally:
		await host.close()


async def test_agent_manual_call_cancellation_returns_terminal_result(tmp_path):
	executor = BlockingCommandExecutor()
	host, agent = await compose_agent(
		tmp_path, capabilities=("shell",), command_executor=executor, workspace=str(tmp_path)
	)
	try:
		pending = asyncio.create_task(
			agent.call_tool("shell", {"command": "ignored"}, options=ToolCallOptions(run_id="manual-cancel"))
		)
		await asyncio.wait_for(executor.started.wait(), 1)
		host.cancel_run("manual-cancel", reason="stop manual call")
		result = await asyncio.wait_for(pending, 1)
		assert not result.success and result.error.code == "tool.call_cancelled"
		assert "stop manual call" in result.error.reason and executor.closed.is_set()
		assert not host.is_run_active("manual-cancel")
	finally:
		await host.close()


async def test_manual_calls_share_agent_and_session_concurrency_gates(tmp_path):
	executor = BlockingCommandExecutor()
	host, agent = await compose_agent(
		tmp_path,
		capabilities=("shell",),
		command_executor=executor,
		workspace=str(tmp_path),
		concurrency=ConcurrencyConfig(max_concurrent_runs=1),
	)

	def options(run_id):
		return ToolCallOptions(run_id=run_id, metadata={"session_id": "same-session"})

	try:
		first = asyncio.create_task(agent.call_tool("shell", {"command": "first"}, options=options("manual-one")))
		await asyncio.wait_for(executor.started.wait(), 1)
		second = asyncio.create_task(agent.call_tool("shell", {"command": "second"}, options=options("manual-two")))
		await asyncio.sleep(0.05)
		assert executor.calls == 1 and not second.done()
		host.cancel_run("manual-one", reason="stop first")
		await asyncio.wait_for(first, 1)
		async with asyncio.timeout(1):
			while executor.calls < 2:
				await asyncio.sleep(0.01)
		host.cancel_run("manual-two", reason="stop second")
		await asyncio.wait_for(second, 1)
	finally:
		await host.close()


async def test_queued_manual_call_is_owned_and_cancellable(tmp_path):
	executor = BlockingCommandExecutor()
	host, agent = await compose_agent(
		tmp_path,
		capabilities=("shell",),
		command_executor=executor,
		workspace=str(tmp_path),
		concurrency=ConcurrencyConfig(max_concurrent_runs=1),
	)
	try:
		first = asyncio.create_task(
			agent.call_tool("shell", {"command": "first"}, options=ToolCallOptions(run_id="manual-first"))
		)
		await asyncio.wait_for(executor.started.wait(), 1)
		second = asyncio.create_task(
			agent.call_tool("shell", {"command": "second"}, options=ToolCallOptions(run_id="manual-queued"))
		)
		async with asyncio.timeout(1):
			while not host.is_run_active("manual-queued"):
				await asyncio.sleep(0)
		cancellation = host.cancel_run("manual-queued", reason="cancel queued")
		assert cancellation.run_id == "manual-queued"
		result = await asyncio.wait_for(second, 1)
		host.cancel_run("manual-first", reason="stop first")
		await asyncio.wait_for(first, 1)
		assert result.error.code == "tool.call_cancelled" and executor.calls == 1
	finally:
		await host.close()


async def test_manual_session_identity_is_snapshotted_before_queueing(tmp_path):
	release = asyncio.Event()
	seen = []
	active = 0

	async def execute(args, context):
		nonlocal active
		seen.append(context["session_id"])
		active += 1
		try:
			await release.wait()
			return ToolOutput.text("ok")
		finally:
			active -= 1

	host, agent = await compose_agent(tmp_path, capabilities=("shell",), workspace=str(tmp_path), session_concurrency=1)
	agent._registry.get("shell").execute = execute
	first_options = ToolCallOptions(run_id="session-first", metadata={"session_id": "A"})
	second_options = ToolCallOptions(run_id="session-second", metadata={"session_id": "A"})
	third_options = ToolCallOptions(run_id="session-third", metadata={"session_id": "B"})
	try:
		first = asyncio.create_task(agent.call_tool("shell", {"command": "first"}, options=first_options))
		async with asyncio.timeout(1):
			while len(seen) < 1:
				await asyncio.sleep(0)
		second = asyncio.create_task(agent.call_tool("shell", {"command": "second"}, options=second_options))
		async with asyncio.timeout(1):
			while not host.is_run_active("session-second"):
				await asyncio.sleep(0)
		second_options.metadata["session_id"] = "B"
		third = asyncio.create_task(agent.call_tool("shell", {"command": "third"}, options=third_options))
		async with asyncio.timeout(1):
			while len(seen) < 2:
				await asyncio.sleep(0)
		assert active == 2
		host.cancel_run("session-first", reason="stop first")
		await asyncio.wait_for(first, 1)
		async with asyncio.timeout(1):
			while len(seen) < 3:
				await asyncio.sleep(0)
		assert seen == ["A", "B", "A"]
		release.set()
		await asyncio.gather(second, third)
	finally:
		release.set()
		await host.close()


@pytest.mark.parametrize("session_id", [0, False, [], "", None])
async def test_manual_call_rejects_invalid_session_identity(tmp_path, session_id):
	host, agent = await compose_agent(tmp_path)
	try:
		with pytest.raises(InvalidArgumentError, match="session_id"):
			await agent.call_tool("get_time", {}, options=ToolCallOptions(metadata={"session_id": session_id}))
	finally:
		await host.close()


async def test_uncooperative_standalone_call_retains_cleanup_ownership(tmp_path):
	executor = UncooperativeCommandExecutor()
	registry = PluginRegistry()
	registry.register_plugin(BuiltinToolsPlugin)
	host = create_host(
		plugin_registry=registry,
		services=HostServices(command_executor=executor, policy_evaluator=CapabilityPolicyEvaluator({"shell"})),
	)
	closed = False
	original_close = host._close_standalone

	async def observe_close(*args, **kwargs):
		nonlocal closed
		closed = True
		return await original_close(*args, **kwargs)

	host._close_standalone = observe_close
	try:
		pending = asyncio.create_task(
			host.call_tool(
				"builtin_tools",
				"shell",
				{"command": "ignored"},
				config={"load": ["shell"]},
				workspace=str(tmp_path),
				options=ToolCallOptions(run_id="standalone-uncooperative"),
			)
		)
		await asyncio.wait_for(executor.started.wait(), 1)
		host.cancel_run("standalone-uncooperative", reason="stop")
		with pytest.raises(ExecutionTimeoutError, match="did not stop within 5 seconds"):
			await asyncio.wait_for(pending, 6)
		assert host.is_run_active("standalone-uncooperative") and not closed
		executor.release.set()
		async with asyncio.timeout(2):
			while host.is_run_active("standalone-uncooperative") or not closed:
				await asyncio.sleep(0.01)
	finally:
		executor.release.set()
		await host.close()


async def test_uncooperative_manual_call_remains_owned_after_timeout(tmp_path):
	executor = UncooperativeCommandExecutor()
	host, agent = await compose_agent(
		tmp_path, capabilities=("shell",), command_executor=executor, workspace=str(tmp_path)
	)
	try:
		pending = asyncio.create_task(
			agent.call_tool("shell", {"command": "ignored"}, options=ToolCallOptions(run_id="manual-uncooperative"))
		)
		await asyncio.wait_for(executor.started.wait(), 1)
		host.cancel_run("manual-uncooperative", reason="stop")
		with pytest.raises(ExecutionTimeoutError, match="did not stop within 5 seconds"):
			await asyncio.wait_for(pending, 6)
		assert host.is_run_active("manual-uncooperative")
		executor.release.set()
		async with asyncio.timeout(1):
			while host.is_run_active("manual-uncooperative"):
				await asyncio.sleep(0.01)
	finally:
		executor.release.set()
		await host.close()


async def test_direct_cancellation_of_manual_call_is_not_converted_to_success(tmp_path):
	executor = BlockingCommandExecutor()
	host, agent = await compose_agent(
		tmp_path, capabilities=("shell",), command_executor=executor, workspace=str(tmp_path)
	)
	try:
		pending = asyncio.create_task(
			agent.call_tool("shell", {"command": "ignored"}, options=ToolCallOptions(run_id="manual-direct-cancel"))
		)
		await asyncio.wait_for(executor.started.wait(), 1)
		pending.cancel()
		with pytest.raises(asyncio.CancelledError):
			await pending
		assert executor.closed.is_set() and not host.is_run_active("manual-direct-cancel")
	finally:
		await host.close()


async def test_agent_manual_call_stops_real_shell_process_group_within_five_seconds(tmp_path):
	host, agent = await compose_agent(
		tmp_path,
		capabilities=("shell",),
		workspace=str(tmp_path),
		command_executor=WorkspaceCommandExecutor(str(tmp_path)),
	)
	code = (
		"import pathlib, subprocess, sys, time; "
		"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
		"pathlib.Path('child.pid').write_text(str(p.pid)); time.sleep(30)"
	)
	command = f"{shlex.quote(sys.executable)} -c {shlex.quote(code)}"
	try:
		pending = asyncio.create_task(
			agent.call_tool("shell", {"command": command}, options=ToolCallOptions(run_id="manual-shell-stop"))
		)
		async with asyncio.timeout(3):
			while not (tmp_path / "child.pid").exists():
				await asyncio.sleep(0.01)
		child_pid = int((tmp_path / "child.pid").read_text())
		started = time.monotonic()
		host.cancel_run("manual-shell-stop", reason="stop shell")
		result = await asyncio.wait_for(pending, 5)
		assert time.monotonic() - started < 5
		assert not result.success and result.error.code == "tool.call_cancelled"
		assert not host.is_run_active("manual-shell-stop")
		async with asyncio.timeout(1):
			while True:
				try:
					os.kill(child_pid, 0)
				except ProcessLookupError:
					break
				await asyncio.sleep(0.01)
	finally:
		await host.close()


async def test_standalone_manual_call_uses_registered_approval_plugin(tmp_path):
	registry = PluginRegistry()
	registry.register_plugins([BuiltinToolsPlugin, HumanInTheLoopPlugin])
	host = create_host(
		plugin_registry=registry, services=HostServices(policy_evaluator=CapabilityPolicyEvaluator({"file_write"}))
	)
	channel = InteractionChannel()
	try:
		pending = asyncio.create_task(
			host.call_tool(
				"builtin_tools",
				"file_write",
				{"path": "secret.txt", "content": "x"},
				config={"load": ["file_write"]},
				workspace=str(tmp_path),
				options=ToolCallOptions(interaction_channel=channel),
			)
		)
		request = await asyncio.wait_for(anext(channel), 1)
		assert request["type"] == "approval_request"
		channel.reply_to_request(request["request_id"], reply={"approved": False, "decision_source": "human"})
		result = await asyncio.wait_for(pending, 1)
		assert not result.success and result.error.code == "tool.rejected_by_human_in_the_loop"
		assert not (tmp_path / "secret.txt").exists()
	finally:
		await host.close()


async def test_host_close_waits_for_standalone_manual_call_cleanup(tmp_path):
	executor = BlockingCommandExecutor()
	registry = PluginRegistry()
	registry.register_plugin(BuiltinToolsPlugin)
	host = create_host(
		plugin_registry=registry,
		services=HostServices(command_executor=executor, policy_evaluator=CapabilityPolicyEvaluator({"shell"})),
	)
	pending = asyncio.create_task(
		host.call_tool(
			"builtin_tools", "shell", {"command": "ignored"}, config={"load": ["shell"]}, workspace=str(tmp_path)
		)
	)
	try:
		await asyncio.wait_for(executor.started.wait(), 1)
		await asyncio.wait_for(host.close(), 5)
		with pytest.raises(asyncio.CancelledError):
			await pending
		assert executor.closed.is_set()
	finally:
		await host.close()


async def test_host_close_stops_standalone_tool_before_disposing_its_resource(tmp_path):
	started = asyncio.Event()
	resource = type("Resource", (), {"closed": False})()
	observed = []

	class ResourcePlugin(BasePlugin):
		category = "capability"
		manifest = behavior_manifest("standalone_resource")
		config_schema = config_schema([])
		required_resources = ("test.resource",)
		tool_declarations = (
			ToolDeclaration(
				"wait",
				"Wait",
				"Wait",
				description="Wait for cancellation.",
				parameters={"type": "object", "properties": {}},
				invocation="standalone",
				availability=None,
			),
		)

		async def close(self):
			resource.closed = True

		def get_tools(self):
			from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution

			async def wait(args, context):
				started.set()
				try:
					await asyncio.Event().wait()
					return ToolOutput.text("done")
				except asyncio.CancelledError:
					observed.append(resource.closed)
					raise

			return [ToolDefinition.from_declaration(self.tool_declarations[0], ToolExecution(execute=wait))]

	registry = PluginRegistry()
	registry.register_plugin(ResourcePlugin)
	host = create_host(plugin_registry=registry, resources={"test.resource": resource})
	pending = asyncio.create_task(host.call_tool("standalone_resource", "wait", {}, config={}, workspace=str(tmp_path)))
	await asyncio.wait_for(started.wait(), 1)
	await host.close()
	with pytest.raises(asyncio.CancelledError):
		await pending
	assert observed == [False] and resource.closed is True


def test_manual_options_only_accept_human_initiator():
	assert ToolCallOptions().initiator == "human"
	with pytest.raises(InvalidArgumentError):
		ToolCallOptions(initiator="agent")
	with pytest.raises(InvalidArgumentError):
		ToolCallOptions(metadata=[])

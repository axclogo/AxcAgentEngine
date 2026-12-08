"""Tool validation precedes durable write intent. 工具参数校验先于持久写入意图。"""

import pytest

from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.plugins.runtime.agent_runtime.plugin_manager import PluginManager
from axc_agent_engine.plugins.runtime.task_runtime.contracts import TASKS
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import TaskBinding, bind_task
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError, TaskErrorCode
from axc_agent_engine.plugins.runtime.tool_runtime.tools.executor import SingleToolExecutor
from axc_agent_engine.plugins.runtime.tool_runtime.tools.orchestrator import ToolExecutionPipeline
from axc_agent_engine.plugins.runtime.tool_runtime.tools.registry import ToolRegistry
from tests.task_fixtures import candidate_response, contract, submitted_event, task_scope
from tests.tooling import declared_tool


async def test_invalid_write_arguments_do_not_create_an_unsettled_effect(service):
	await service.submit(contract(), "root")
	lease = await service.claim("task", "worker", 1)

	async def write(args, context):
		raise AssertionError("Invalid arguments must not invoke the writer")

	registry = ToolRegistry()
	registry.register(
		declared_tool(
			name="write",
			display_name="写入",
			execute=write,
			is_read_only=False,
			parameters={"type": "object", "required": ["value"], "properties": {"value": {"type": "string"}}},
		)
	)
	pipeline = ToolExecutionPipeline(registry, PluginManager([]), ExecutionContext())
	with bind_task(TaskBinding(contract(), lease, service, "required")):
		result = await pipeline.execute_single({"id": "call", "function": {"name": "write", "arguments": "{}"}})
	assert not result.success
	assert (await service.get("task")).attempts[-1].effects == ()


async def test_task_protocol_failures_are_not_converted_to_retryable_tool_text():
	calls = []

	async def inspect(args, context):
		calls.append("called")
		raise TaskError(TaskErrorCode.OWNERSHIP_CONFLICT, "network callback has an expired owner")

	tool = declared_tool(name="inspect", execute=inspect, is_read_only=True)
	with pytest.raises(TaskError):
		await SingleToolExecutor().execute(tool, {})
	assert calls == ["called"]


@pytest.mark.parametrize("invalid", ["extra", "nested", "strict_number", "reference", "empty_checks"])
async def test_invalid_delegation_does_not_leave_phantom_write(service, invalid):
	from axc_agent_engine.extensions.execution import ExecutionConfig
	from axc_agent_engine.plugins.runtime.task_runtime.domain.execution_scope import task_execution_scope
	from axc_agent_engine.plugins.runtime.task_runtime.domain.ownership import lease_for
	from tests.plugins.test_collaboration_plugin import plugin_runtime, proposal
	from tests.tasks.test_store_service import candidate

	plugin, runtime = await plugin_runtime(service)
	args = proposal()
	if invalid == "extra":
		args["max_attempts"] = 2
	elif invalid == "nested":
		args["checks"][0]["unexpected"] = True
	elif invalid == "strict_number":
		args["policy"] = {"max_attempts": 1.0}
	elif invalid == "empty_checks":
		args["checks"] = []
	else:
		args["inputs"] = ["invented-reference"]
	registry = ToolRegistry()
	for tool in plugin.get_tools():
		registry.register(tool)
	ctx = ExecutionContext(config=ExecutionConfig(allowed_capabilities=frozenset({"agent_call"})))
	pipeline = ToolExecutionPipeline(registry, PluginManager([]), ctx)
	record = await runtime.get_task("task")
	lease = lease_for(record)
	try:
		with bind_task(TaskBinding(record.contract, lease, runtime.service, "required")), task_execution_scope("task"):
			result = await pipeline.execute_single({"id": "bad", "name": "delegate_task", "arguments": args})
		assert not result.success
		assert len(await runtime.service.list_tasks()) == 1
		await candidate(runtime.service, lease)
		assert (await runtime.get_task("task")).attempts[-1].effects == ()
	finally:
		await runtime.close()


async def test_invalid_batch_never_registers_write_or_creates_children(service):
	from axc_agent_engine.extensions.context import PluginContext
	from axc_agent_engine.extensions.execution import ExecutionConfig
	from axc_agent_engine.host import SwarmPlugin
	from axc_agent_engine.plugins.runtime.task_runtime.domain.ownership import lease_for
	from tests.plugins.test_collaboration_plugin import plugin_runtime, proposal

	_, runtime = await plugin_runtime(service)
	plugin = SwarmPlugin()
	plugin.initialize({}, PluginContext(capabilities=task_scope(runtime)))
	registry = ToolRegistry()
	registry.register(plugin.get_tools()[0])
	ctx = ExecutionContext(config=ExecutionConfig(allowed_capabilities=frozenset({"agent_call"})))
	record = await runtime.get_task("task")
	args = {"tasks": [proposal("valid"), {**proposal("bad"), "unexpected": True}]}
	try:
		with bind_task(TaskBinding(record.contract, lease_for(record), runtime.service, "required")):
			results = await ToolExecutionPipeline(registry, PluginManager([]), ctx).execute(
				[{"id": "batch", "name": "delegate_tasks", "arguments": args}]
			)
		assert not results[0].success and "unexpected" in results[0].error
		assert len(await runtime.service.list_tasks()) == 1
		assert (await runtime.get_task("task")).attempts[-1].effects == ()
	finally:
		await runtime.close()


async def test_rejected_extra_delegation_after_child_acceptance_does_not_block_root(store, tmp_path):
	from axc_agent_engine.plugins.runtime.task_runtime.models import RequirementRevision
	from tests.engine.test_engine_task_lifecycle import SequenceLLMProvider
	from tests.plugins.test_collaboration_plugin import proposal
	from tests.tasks.test_information_flow import call, load_model, make_engine
	from tests.tasks.test_runtime import resources, response

	bad = {**proposal("never-created"), "checks": []}
	model = SequenceLLMProvider(
		[
			call("delegate_task", proposal("child")),
			call("wait_task", {"task_id": "child"}),
			call("delegate_task", bad),
			candidate_response(response()),
		]
	)
	engine = make_engine(resources(store))
	try:
		await load_model(engine, tmp_path / "lead.yaml", "lead", model)
		await load_model(
			engine, tmp_path / "worker.yaml", "worker", SequenceLLMProvider([candidate_response(response())])
		)
		await engine.capabilities.require(TASKS).requirements.create(
			RequirementRevision(scope_id="project", requirement_id="R1", revision=1, source_text="计数必须为正整数。")
		)
		await engine.capabilities.require(TASKS).submit_task(
			contract().model_copy(update={"agent_name": "lead"}), "root"
		)
		result = await engine.capabilities.require(TASKS).execute_task("task")
		assert result.status == "accepted", result.attempts[-1].error
		assert [(effect.tool_name, effect.status) for effect in result.attempts[-1].effects] == [
			("delegate_task", "known"),
			("wait_task", "known"),
		]
		assert len(await engine.capabilities.require(TASKS).service.list_tasks()) == 2
		assert any("at least 1 item" in message.get("content", "") for message in model.calls[-1])
	finally:
		await engine.close()


async def test_wait_returns_persisted_child_failure_and_settles_only_its_own_invocation(service):
	from types import SimpleNamespace

	from axc_agent_engine.extensions.context import PluginContext
	from axc_agent_engine.extensions.execution import ExecutionConfig
	from axc_agent_engine.plugins.general.coordination.collaboration.plugin import CollaborationPlugin
	from axc_agent_engine.plugins.runtime.task_runtime.domain.execution import AgentTaskExecutor
	from axc_agent_engine.plugins.runtime.task_runtime.domain.execution_scope import task_execution_scope
	from axc_agent_engine.plugins.runtime.task_runtime.domain.runtime import TaskRuntime
	from tests.plugins.test_collaboration_plugin import proposal
	from tests.tasks.test_runtime import resources, response

	async def stream(*args, **kwargs):
		yield await submitted_event(response(0))

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda _: SimpleNamespace(stream_run=stream)))
	plugin = CollaborationPlugin()
	plugin.initialize({}, PluginContext(capabilities=task_scope(runtime)))
	await runtime.submit_task(contract(), "root")
	lease = await runtime.service.claim("task", "worker", 1)
	registry = ToolRegistry()
	for tool in plugin.get_tools():
		registry.register(tool)
	pipeline = ToolExecutionPipeline(
		registry,
		PluginManager([]),
		ExecutionContext(config=ExecutionConfig(allowed_capabilities=frozenset({"agent_call"}))),
	)
	try:
		with bind_task(TaskBinding(contract(), lease, runtime.service, "required")), task_execution_scope("task"):
			await plugin._delegate(proposal(), {})
			result = await pipeline.execute_single(
				{"id": "wait", "name": "wait_task", "arguments": {"task_id": "child"}}
			)
		assert result.success
		assert result.output.content["status"] == "blocked"
		assert "minimum" in result.output.content["reason"]
		assert (await runtime.get_task("task")).status == "running"
		assert [(e.tool_name, e.status) for e in (await runtime.get_task("task")).attempts[-1].effects] == [
			("wait_task", "known")
		]
		child = await runtime.get_task("child")
		assert child.attempts[-1].reconciliation_required
		assert child.attempts[-1].verifications == ()
		await assert_parent_cannot_accept_failed_child(runtime, lease)
	finally:
		await runtime.close()


async def test_domain_preflight_error_preserves_identity_and_never_begins_write():
	from unittest.mock import AsyncMock

	error = TaskError(TaskErrorCode.INVALID_CONTRACT, "Invalid reserved schema definition")

	async def validate(arguments):
		raise error

	write, before = AsyncMock(), AsyncMock()
	tool = declared_tool(name="checked", execute=write, validate_arguments=validate)
	with pytest.raises(TaskError) as caught:
		await SingleToolExecutor().execute(tool, {}, before_execute=before)
	assert caught.value is error
	write.assert_not_awaited()
	before.assert_not_awaited()


async def assert_parent_cannot_accept_failed_child(runtime, lease):
	from axc_agent_engine.plugins.runtime.task_runtime.models import VerificationRecord
	from axc_agent_engine.plugins.runtime.task_runtime.verification import result_hash
	from tests.tasks.test_store_service import candidate

	result = await candidate(runtime.service, lease)
	await runtime.service.begin_verification(lease)
	check = VerificationRecord(
		check_id="count",
		verifier_id="test_verifier",
		contract_hash=result.contract_hash,
		result_hash=result_hash(result),
		passed=True,
		detail="Count fixture matches; child status must still be checked.",
	)
	with pytest.raises(TaskError, match="child or dependency is not accepted"):
		await runtime.service.finish_verification(lease, (check,))


@pytest.mark.parametrize("invalid", ["verifier", "policy", "dependency", "reused_id", "cancel_version"])
async def test_preflight_rejections_do_not_leave_durable_write_intent(service, invalid):
	from axc_agent_engine.extensions.execution import ExecutionConfig
	from axc_agent_engine.plugins.runtime.task_runtime.domain.execution_scope import task_execution_scope
	from axc_agent_engine.plugins.runtime.task_runtime.domain.ownership import lease_for
	from tests.plugins.test_collaboration_plugin import plugin_runtime, proposal

	plugin, runtime = await plugin_runtime(service)
	args, name = proposal(), "delegate_task"
	if invalid == "verifier":
		args["checks"][0]["verifier_id"] = "python_source_constraints"
	elif invalid == "policy":
		args["policy"] = {"max_attempts": 2}
	elif invalid == "dependency":
		args["dependencies"] = ["not_created"]
	elif invalid == "reused_id":
		args["task_id"] = "task"
	else:
		name, args = "cancel_task", {"task_id": "child", "expected_version": 999, "reason": "stop"}
	registry = ToolRegistry()
	for tool in plugin.get_tools():
		registry.register(tool)
	ctx = ExecutionContext(config=ExecutionConfig(allowed_capabilities=frozenset({"agent_call"})))
	pipeline = ToolExecutionPipeline(registry, PluginManager([]), ctx)
	parent = await runtime.get_task("task")
	try:
		with (
			bind_task(TaskBinding(parent.contract, lease_for(parent), runtime.service, "required")),
			task_execution_scope("task"),
		):
			if invalid == "cancel_version":
				await plugin._delegate(proposal(), {})
			if invalid == "verifier":
				result = await pipeline.execute_single({"id": "bad", "name": name, "arguments": args})
				assert not result.success and result.error_code == "tool.invalid_arguments"
				assert "must be one of" in result.error
			else:
				with pytest.raises(TaskError):
					await pipeline.execute_single({"id": "bad", "name": name, "arguments": args})
		assert (await runtime.get_task("task")).attempts[-1].effects == ()
		assert len(await runtime.service.list_tasks()) == (2 if invalid == "cancel_version" else 1)
	finally:
		await runtime.close()


async def test_illegal_verifier_rule_is_correctable_before_write_intent(service):
	from axc_agent_engine.extensions.execution import ExecutionConfig
	from axc_agent_engine.plugins.runtime.task_runtime.domain.execution_scope import task_execution_scope
	from axc_agent_engine.plugins.runtime.task_runtime.domain.ownership import lease_for
	from tests.plugins.test_collaboration_plugin import plugin_runtime, proposal

	plugin, runtime = await plugin_runtime(service)
	registry = ToolRegistry()
	for tool in plugin.get_tools():
		registry.register(tool)
	pipeline = ToolExecutionPipeline(
		registry,
		PluginManager([]),
		ExecutionContext(
			config=ExecutionConfig(allowed_capabilities=frozenset({"agent_call"})),
		),
	)
	parent = await runtime.get_task("task")
	try:
		with (
			bind_task(TaskBinding(parent.contract, lease_for(parent), runtime.service, "required")),
			task_execution_scope("task"),
		):
			args = proposal()
			args["checks"][0]["rule"] = {"undeclared": True}
			result = await pipeline.execute_single({"id": "invalid", "name": "delegate_task", "arguments": args})
			assert not result.success and "Additional properties" in result.error
			assert len(await runtime.service.list_tasks()) == 1
			assert (await runtime.get_task("task")).attempts[-1].effects == ()
			result = await pipeline.execute_single({"id": "fixed", "name": "delegate_task", "arguments": proposal()})
			assert result.success
			assert len(await runtime.service.list_tasks()) == 2
			assert [e.status for e in (await runtime.get_task("task")).attempts[-1].effects] == ["known"]
	finally:
		await runtime.close()

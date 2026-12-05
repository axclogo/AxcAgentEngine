"""Task delegation enforces ancestry, source requirements and scope. 委派强制检查父任务、原始需求和作用域。"""

from types import SimpleNamespace

import pytest

from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.plugins.general.coordination.collaboration.plugin import CollaborationPlugin
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution import AgentTaskExecutor
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution_scope import task_execution_scope
from axc_agent_engine.plugins.runtime.task_runtime.domain.runtime import TaskRuntime
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError
from axc_agent_engine.plugins.runtime.task_runtime.models import Constraint, TaskStatus
from tests.task_fixtures import contract, submitted_event, task_scope
from tests.tasks.test_runtime import resources, response


def proposal(task_id="child"):
	root = contract(task_id).model_dump(mode="json")
	return {
		"task_id": task_id,
		"idempotency_key": task_id,
		"agent_name": "worker",
		"objective": "完成子任务",
		"requirement_ids": ["R1"],
		"output_schema": root["output_schema"],
		"checks": root["checks"],
	}


async def plugin_runtime(service, config=None, root=None):
	async def stream(*args, **kwargs):
		yield await submitted_event(response())

	agent = SimpleNamespace(name="worker", description="测试智能体", stream_run=stream)
	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda name: agent if name == "worker" else None))
	plugin = CollaborationPlugin()
	plugin.initialize(config or {}, PluginContext(capabilities=task_scope(runtime), agent_lister=lambda: [agent]))
	await runtime.submit_task(root or contract(), "root")
	await runtime.service.claim("task", "host", 1)
	return plugin, runtime


async def test_delegation_inherits_source_revisions_and_is_idempotent(service):
	plugin, runtime = await plugin_runtime(service)
	with task_execution_scope("task"):
		first = await plugin._delegate(proposal(), {})
		second = await plugin._delegate(proposal(), {})
		assert first.content == second.content
		result = await plugin._wait({"task_id": "child"}, {})
		assert result.content["status"] == "accepted"
		assert result.content["attempts"][-1]["result"]["output"] == {"count": 1}
	child = await runtime.get_task("child")
	assert child.contract.parent_task_id == "task"
	assert child.contract.requirements == contract().requirements
	assert len(await runtime.service.list_tasks()) == 2
	await runtime.close()


@pytest.mark.parametrize("args", [{}, {"task_id": "child", "timeout_seconds": -1}])
async def test_wait_invalid_arguments_remain_correctable_tool_feedback(service, args):
	from axc_agent_engine.extensions.execution import ExecutionConfig, ExecutionContext
	from axc_agent_engine.plugins.runtime.tool_runtime.tools.registry import ToolRegistry
	from tests.tool_host import host_tool_calls

	plugin, runtime = await plugin_runtime(service)
	registry = ToolRegistry()
	registry.register_many(plugin.get_tools())
	ctx = ExecutionContext(config=ExecutionConfig(allowed_capabilities=frozenset({"agent_call"})))
	try:
		with task_execution_scope("task"):
			results = await host_tool_calls([{"name": "wait_task", "arguments": args}], registry, [], ctx)
		assert not results[0].success
		assert "TaskWait" in results[0].error
		assert (await runtime.get_task("task")).status == TaskStatus.RUNNING
	finally:
		await runtime.close()


async def test_tool_cannot_forge_parent_or_escape_current_tree(service):
	plugin, runtime = await plugin_runtime(service)
	with pytest.raises(TaskError, match="executing task"):
		await plugin._delegate(proposal(), {})
	await runtime.submit_task(contract("unrelated"), "unrelated")
	with task_execution_scope("task"):
		with pytest.raises(TaskError):
			await plugin._delegate({**proposal(), "parent_task_id": "unrelated"}, {})
		with pytest.raises(TaskError, match="outside"):
			await plugin._inspect({"task_id": "unrelated"}, {})
		with pytest.raises(TaskError, match="descendants"):
			await plugin._wait({"task_id": "task"}, {})
	await runtime.close()


async def test_agent_policy_is_applied_to_list_and_dispatch(service):
	plugin, runtime = await plugin_runtime(service, {"denied_agents": ["worker"]})
	assert (await plugin._list({}, {})).content == {"agents": []}
	with task_execution_scope("task"), pytest.raises(TaskError, match="not allowed"):
		await plugin._delegate(proposal(), {})
	assert len(await runtime.service.list_tasks()) == 1
	await runtime.close()


async def test_cancel_preserves_actual_state_and_revision_check(service):
	plugin, runtime = await plugin_runtime(service)
	with task_execution_scope("task"):
		await plugin._delegate(proposal(), {})
		with pytest.raises(TaskError, match="changed"):
			await plugin._cancel({"task_id": "child", "expected_version": 2, "reason": "stop"}, {})
		result = await plugin._cancel({"task_id": "child", "expected_version": 1, "reason": "stop"}, {})
		assert result.content["status"] == TaskStatus.CANCELLED
		assert (await plugin._inspect({"task_id": "child"}, {})).content["status"] == "cancelled"
	await runtime.close()


async def test_required_constraints_are_inherited_without_model_copying(service):
	constraint = Constraint(constraint_id="C1", text="不能删除文件")
	root = contract().model_copy(update={"constraints": (constraint,)})
	plugin, runtime = await plugin_runtime(service, root=root)
	with task_execution_scope("task"):
		await plugin._delegate(proposal(), {})
	assert (await runtime.get_task("child")).contract.constraints == (constraint,)
	await runtime.close()


def test_plugin_requires_host_task_resources_and_removes_old_tools():
	with pytest.raises(ValueError, match="TaskResources"):
		CollaborationPlugin().initialize({}, PluginContext())
	assert {item.name for item in CollaborationPlugin.tool_declarations} == {
		"agent_list",
		"delegate_task",
		"inspect_task",
		"wait_task",
		"cancel_task",
		"publish_task_artifact",
		"reconcile_task",
	}


async def test_model_tool_schemas_are_english_and_host_descriptions_are_verbatim(service):
	import json
	import re

	plugin, runtime = await plugin_runtime(service)
	try:
		declared = {item.name: item for item in plugin.tool_declarations}
		tools = plugin.get_tools()
		assert len(tools) == len(declared) == 7
		for tool in tools:
			assert tool.description == declared[tool.name].description
			assert tool.description != declared[tool.name].display_name
			assert not re.search(r"[\u3400-\u9fff]", json.dumps(tool.to_openai_schema(), ensure_ascii=False))
		output = await plugin._list({}, {})
		assert output.content == {"agents": [{"name": "worker", "description": "测试智能体"}]}
		assert json.loads(output.context_view())["agents"][0]["description"] == "测试智能体"
	finally:
		await runtime.close()

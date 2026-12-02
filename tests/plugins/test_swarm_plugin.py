"""Swarm uses one transactional task DAG. Swarm 使用统一的事务任务依赖图。"""

import pytest

from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.plugins.general.coordination.swarm.plugin import SwarmPlugin
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution_scope import task_execution_scope
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError
from tests.plugins.test_collaboration_plugin import plugin_runtime, proposal
from tests.task_fixtures import task_scope


async def test_swarm_accepts_forward_dependency_and_keeps_structured_results(service):
	_, runtime = await plugin_runtime(service)
	plugin = SwarmPlugin()
	plugin.initialize({}, PluginContext(capabilities=task_scope(runtime)))
	with task_execution_scope("task"):
		result = await plugin._delegate(
			{
				"tasks": [
					{**proposal("consumer"), "dependencies": ["producer"]},
					proposal("producer"),
				]
			},
			{},
		)
	assert [item["contract"]["task_id"] for item in result.content["tasks"]] == ["consumer", "producer"]
	assert all(item["status"] == "accepted" for item in result.content["tasks"])
	assert result.content["tasks"][0]["attempts"][-1]["result"]["output"] == {"count": 1}
	await runtime.close()


async def test_swarm_invalid_member_does_not_create_any_children(service):
	_, runtime = await plugin_runtime(service)
	plugin = SwarmPlugin()
	plugin.initialize({"denied_agents": ["secret"]}, PluginContext(capabilities=task_scope(runtime)))
	with task_execution_scope("task"), pytest.raises(TaskError, match="not allowed"):
		await plugin._delegate({"tasks": [proposal("good"), {**proposal("bad"), "agent_name": "secret"}]}, {})
	assert len(await runtime.service.list_tasks()) == 1
	await runtime.close()


async def test_swarm_cycle_does_not_commit_any_member(service):
	_, runtime = await plugin_runtime(service)
	plugin = SwarmPlugin()
	plugin.initialize({}, PluginContext(capabilities=task_scope(runtime)))
	with task_execution_scope("task"), pytest.raises(TaskError, match="cycle"):
		await plugin._delegate(
			{
				"tasks": [
					{**proposal("a"), "dependencies": ["b"]},
					{**proposal("b"), "dependencies": ["a"]},
				]
			},
			{},
		)
	assert len(await runtime.service.list_tasks()) == 1
	await runtime.close()


def test_swarm_requires_task_resources_and_does_not_expose_string_dispatch():
	with pytest.raises(ValueError, match="TaskResources"):
		SwarmPlugin().initialize({}, PluginContext())
	assert [item.name for item in SwarmPlugin.tool_declarations] == ["delegate_tasks"]

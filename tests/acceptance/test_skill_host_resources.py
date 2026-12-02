"""Skill execution and persistence obey explicit host resources. 技能执行与持久化遵守显式宿主资源。"""

import json

import pytest

from axc_agent_engine.adapters.commands.local import LocalSubprocessExecutor
from axc_agent_engine.host import (
	AgentModels,
	HostServices,
	InMemoryArtifactStore,
	InMemoryAuditSink,
	LLMMessage,
	LLMResponse,
	MissingServiceError,
	PluginRegistry,
	ReActPlugin,
	SkillPlugin,
	create_host,
)
from tests.engine.test_public_agent_api import PublicModel
from tests.plugins.test_skill_plugin import _create_skill


class EmptyAuditSink(InMemoryAuditSink):
	def __bool__(self):
		return False


class EmptyArtifactStore(InMemoryArtifactStore):
	def __bool__(self):
		return False


class HostExecutor(LocalSubprocessExecutor):
	def __init__(self):
		super().__init__()
		self.calls = []

	def __bool__(self):
		return False

	async def run(self, spec):
		self.calls.append(spec)
		return await super().run(spec)


class SkillModel(PublicModel):
	def __init__(self, tool_name):
		super().__init__()
		self.tool_name = tool_name

	async def chat(self, messages, tools=None, **kwargs):
		if any(message.get("role") == "tool" for message in messages):
			return await super().chat(messages, tools, **kwargs)
		arguments = {"skill_name": "demo"}
		if self.tool_name == "run_skill_script":
			arguments["script_name"] = "run.py"
		return LLMResponse(
			LLMMessage(
				tool_calls=[
					{
						"id": "skill-1",
						"type": "function",
						"function": {"name": self.tool_name, "arguments": json.dumps(arguments)},
					}
				]
			)
		)


async def _host(tmp_path, services):
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, SkillPlugin])
	host = create_host(plugin_registry=registry, services=services)
	path = tmp_path / "worker.yaml"
	path.write_text(
		"name: worker\nruntime: {allowed_capabilities: [shell, skill_read]}\nplugins:\n"
		f"  react: {{enabled: true}}\n  skill: {{enabled: true, paths: [{json.dumps(str(tmp_path))}], "
		"max_skill_content_chars: 100}\n"
	)
	return host, host.load_agent_template(path)


@pytest.mark.parametrize("injected", [False, True])
async def test_skill_script_requires_and_uses_exact_host_executor(tmp_path, injected):
	skill = _create_skill(tmp_path)
	marker = skill / "scripts" / "written.txt"
	(skill / "scripts" / "run.py").write_text("from pathlib import Path\nPath('written.txt').write_text('done')")
	executor = HostExecutor() if injected else None
	audit = EmptyAuditSink()
	host, template = await _host(tmp_path, HostServices(command_executor=executor, audit_sink=audit))
	try:
		agent = await template.instantiate(models=AgentModels(default=SkillModel("run_skill_script")))
		if injected:
			assert await agent.run("run skill") == "answer"
		else:
			with pytest.raises(MissingServiceError, match="CommandExecutor"):
				await agent.run("run skill")
	finally:
		await host.close()
	assert marker.exists() is injected
	if injected:
		assert marker.read_text() == "done"
		assert len(executor.calls) == 1
		assert len(await audit.list_events("skill_script_executed")) == 1


async def test_large_skill_uses_falsey_host_artifact_and_audit_stores(tmp_path):
	_create_skill(tmp_path, body="large skill content\n" * 50)
	store, audit = EmptyArtifactStore(), EmptyAuditSink()
	host, template = await _host(tmp_path, HostServices(artifact_store=store, audit_sink=audit))
	try:
		agent = await template.instantiate(models=AgentModels(default=SkillModel("load_skill")))
		assert await agent.run("load skill") == "answer"
	finally:
		await host.close()
	events = await audit.list_events("skill_loaded")
	assert len(events) == 1
	ref = await store.get_artifact(events[0].metadata["artifact_id"])
	assert ref.size > 100
	assert "large skill content" in (await store.read_artifact(ref.id)).content

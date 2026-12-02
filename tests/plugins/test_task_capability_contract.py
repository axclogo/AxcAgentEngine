"""Consumers depend on task capabilities, never runtime internals. 消费者依赖任务能力而非运行时内部结构。"""

import ast
import subprocess
import sys
from pathlib import Path

import axc_agent_engine
from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.kernel import Scope
from axc_agent_engine.plugins.general.coordination.collaboration.plugin import CollaborationPlugin
from axc_agent_engine.plugins.general.coordination.swarm.plugin import SwarmPlugin
from axc_agent_engine.plugins.runtime.task_runtime.contracts import TASKS
from tests.plugin_inventory import discover_plugins


class ReplacementAccess:
	def __init__(self):
		self.proposals = []

	def parameter_schema(self, schema):
		return schema

	def reconciliation_tool(self):
		return ToolDefinition(name="reconcile_task", display_name="Reconcile", description="Check effects")

	def output(self, record):
		return ToolOutput.json_output(record)

	async def delegate(self, proposal):
		self.proposals.append(proposal)
		return {"replacement": proposal.task_id}

	async def delegate_batch(self, batch):
		return [await self.delegate(proposal) for proposal in batch.tasks]


class ReplacementTasks:
	def __init__(self):
		self.access = ReplacementAccess()
		self.policies = []

	def delegation_access(self, allowed, denied):
		self.policies.append((allowed, denied))
		return self.access


def proposal():
	return {
		"task_id": "child",
		"idempotency_key": "child",
		"agent_name": "worker",
		"objective": "Check the artifact",
		"requirement_ids": ["R1"],
		"output_schema": {"type": "object"},
		"checks": [{"check_id": "check", "verifier_id": "verify", "requirement_ids": ["R1"]}],
	}


async def test_collaboration_and_swarm_accept_non_inheriting_task_provider():
	scope, replacement = Scope(), ReplacementTasks()
	scope.provide(TASKS, replacement)
	context = PluginContext(capabilities=scope)
	for plugin in (CollaborationPlugin(), SwarmPlugin()):
		plugin.initialize({"allowed_agents": ["worker"], "denied_agents": ["secret"]}, context)
		assert plugin.get_tools()
		arguments = proposal() if isinstance(plugin, CollaborationPlugin) else {"tasks": [proposal()]}
		output = await plugin._delegate(arguments, {})
		assert "replacement" in str(output.content)
	assert len(replacement.access.proposals) == 2
	assert replacement.policies == [(frozenset({"worker"}), frozenset({"secret"}))] * 2
	await scope.close()


def test_public_task_types_do_not_import_private_runtime():
	code = """
import sys
from axc_agent_engine.plugins.runtime.task_runtime.contracts import TASKS, TaskRuntime, DelegationPort
from axc_agent_engine.plugins.runtime.task_runtime.models import TaskContract
from axc_agent_engine.plugins.runtime.task_runtime.resources import TaskResources
from axc_agent_engine.plugins.runtime.task_runtime.verification import VerificationInput, VerifierRegistry
assert not any(name.startswith('axc_agent_engine.plugins.runtime.task_runtime.domain') for name in sys.modules)
assert 'resources' not in TaskRuntime.__dict__
assert 'service' not in TaskRuntime.__dict__
"""
	result = subprocess.run([sys.executable, "-c", code], check=False, capture_output=True, text=True, timeout=20)
	assert result.returncode == 0, result.stderr


def test_task_consumers_never_import_private_task_or_react_implementation():
	root = Path(axc_agent_engine.__file__).resolve().parent / "plugins"
	packages = {item.entries[0].package_id: item for item in discover_plugins(root)}
	for name in ("collaboration", "swarm", "por"):
		for path in packages[name].root.rglob("*.py"):
			for node in ast.walk(ast.parse(path.read_text())):
				if isinstance(node, ast.ImportFrom):
					assert not (node.module or "").startswith(
						(
							f"{packages['task_runtime'].module}.domain",
							packages["react"].module,
						)
					), path

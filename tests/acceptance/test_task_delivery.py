"""Deliver real files through public task APIs and durable stores. 通过公开任务接口和持久库交付真实文件。"""

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest

from axc_agent_engine.adapters.storage.git_workspaces import GitWorktreeProvider
from axc_agent_engine.adapters.storage.sqlite_tasks import SQLiteTaskStore
from axc_agent_engine.adapters.storage.task_artifacts import FileTaskArtifactStore
from axc_agent_engine.bundles.builtin import BuiltinToolsPlugin
from axc_agent_engine.bundles.default import create_host
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.schema import LLMMessage, LLMResponse, LLMStreamChunk, ToolDefinition, ToolExecution
from axc_agent_engine.host import TaskRunOptionsFactory, Verifier, WorkspaceProvider
from axc_agent_engine.plugins.general.coordination.collaboration.plugin import CollaborationPlugin
from axc_agent_engine.plugins.general.coordination.swarm.plugin import SwarmPlugin
from axc_agent_engine.plugins.general.reasoning.codeact.plugin import CodeActPlugin
from axc_agent_engine.plugins.general.reasoning.eo.plugin import EOPlugin
from axc_agent_engine.plugins.general.reasoning.por.plugin import PORPlugin
from axc_agent_engine.plugins.general.reasoning.ptc.plugin import PTCPlugin
from axc_agent_engine.plugins.general.reasoning.react.plugin import ReActPlugin
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	AcceptanceCheck,
	EffectResolution,
	ExecutionPolicy,
	RequirementRef,
	RequirementRevision,
	TaskContract,
	VerificationRecord,
	WorkspaceSpec,
)
from axc_agent_engine.plugins.runtime.task_runtime.plugin import task_runtime_plugin
from axc_agent_engine.plugins.runtime.task_runtime.resources import TaskResources
from axc_agent_engine.plugins.runtime.task_runtime.verification import VerifierRegistry, result_hash
from tests.manifests import behavior_manifest


def tool(name, arguments):
	return LLMResponse(
		message=LLMMessage(
			tool_calls=[
				{
					"id": f"{name}-{uuid4().hex}",
					"type": "function",
					"function": {"name": name, "arguments": json.dumps(arguments)},
				}
			]
		)
	)


def candidate(value, artifacts=()):
	return tool(
		"submit_task_result",
		{"output": {"value": value}, "completed_requirements": ["R1"], "artifacts": list(artifacts)},
	)


class DeliveryModel:
	"""Script only model responses; execute every tool normally. 仅编排模型响应，工具全部真实执行。"""

	model = "offline-delivery"
	tool_name_mapping = None

	def __init__(self, responses, barrier=None):
		self.responses = iter(responses)
		self.barrier = barrier
		self.started = False

	async def chat(self, messages, tools=None, **kwargs):
		if not self.started:
			self.started = True
			if self.barrier:
				await asyncio.wait_for(self.barrier.wait(), 10)
		response = next(self.responses)
		if callable(response):
			return response(messages)
		return response

	async def stream(self, messages, tools=None, **kwargs):
		response = await self.chat(messages, tools, **kwargs)
		for index, call in enumerate(response.message.tool_calls or []):
			yield LLMStreamChunk(tool_call_delta={**call, "index": index})
		if response.message.content:
			yield LLMStreamChunk(content_delta=response.message.content)

	async def close(self):
		pass


def git(repository, *arguments):
	return subprocess.run(
		[
			"git",
			"-c",
			"core.hooksPath=/dev/null",
			"-c",
			"user.name=Acceptance",
			"-c",
			"user.email=acceptance@example.invalid",
			"-C",
			str(repository),
			*arguments,
		],
		check=True,
		capture_output=True,
		text=True,
	).stdout.strip()


def repository_at(root):
	repository = root / "source"
	(repository / "src").mkdir(parents=True)
	(repository / "src/.keep").write_text("")
	git(repository, "init")
	git(repository, "add", ".")
	git(repository, "commit", "--no-gpg-sign", "-m", "base")
	return WorkspaceSpec(base_revision=git(repository, "rev-parse", "HEAD"), allowed_paths=("src",))


async def verify_delivery(request):
	attempt = request.record.attempts[-1]
	result = attempt.result
	task_id = request.record.contract.task_id
	expected = {"a": 2, "b": 3, "parent": 5, "integration": 5, "correction": 7}[task_id]
	passed = result.output == {"value": expected}
	if task_id == "parent":
		passed &= {r.contract.task_id for r in request.related_tasks} == {"a", "b"}
		passed &= all(r.status == "accepted" for r in request.related_tasks)
	elif task_id == "integration":
		process = await asyncio.create_subprocess_exec(
			sys.executable,
			"-c",
			"from pathlib import Path; print(sum(int(Path(p).read_text()) for p in ('src/a.txt', 'src/b.txt')))",
			cwd=attempt.workspace.root,
			stdout=asyncio.subprocess.PIPE,
		)
		stdout, _ = await process.communicate()
		passed &= process.returncode == 0 and stdout == b"5\n"
	else:
		passed &= Path(attempt.workspace.root, f"src/{task_id}.txt").read_text() == f"{expected}\n"
	patch = await request.artifacts.read(attempt.workspace.patch)
	passed &= attempt.workspace.patch in result.artifacts
	if task_id != "parent":
		passed &= b"diff --git" in patch
	for ref in result.artifacts:
		if ref.media_type == "text/plain":
			passed &= await request.artifacts.read(ref) == f"{expected}\n".encode()
	return VerificationRecord(
		check_id=request.check.check_id,
		verifier_id=request.check.verifier_id,
		contract_hash=request.record.contract.digest,
		result_hash=result_hash(result),
		passed=passed,
		evidence=result.artifacts,
		detail="Independent file, immutable patch and integration subprocess checks.",
	)


async def compose(
	root,
	verifier: Verifier = verify_delivery,
	ledger=None,
	run_options: TaskRunOptionsFactory | None = None,
	workspace_provider: WorkspaceProvider | None = None,
):
	for name in ("artifacts", "worktrees"):
		(root / name).mkdir(exist_ok=True)
	store = SQLiteTaskStore(root / "tasks.sqlite")
	await store.initialize()
	artifacts = FileTaskArtifactStore(root / "artifacts")
	verifiers = VerifierRegistry()
	verifiers.register_verifier(
		"delivery",
		verifier,
		description="Check actual delivered files independently",
		rule_schema={"type": "object", "additionalProperties": False},
	)
	workspaces = (
		workspace_provider
		if workspace_provider is not None
		else GitWorktreeProvider(root / "source", root / "worktrees")
	)
	resources = TaskResources(
		scope_id="delivery",
		store=store,
		artifacts=artifacts,
		verifiers=verifiers,
		workspaces=workspaces,
		run_options=run_options,
	)
	registry = PluginRegistry()
	for plugin in (
		BuiltinToolsPlugin,
		CollaborationPlugin,
		SwarmPlugin,
		PORPlugin,
		ReActPlugin,
		EOPlugin,
		CodeActPlugin,
		PTCPlugin,
		LedgerPlugin,
	):
		registry.register_plugin(plugin)
	host = create_host(
		plugin_registry=registry,
		runtime_plugins=(task_runtime_plugin(resources),),
		resources={"ledger": ledger} if ledger is not None else {},
	)
	return host, artifacts


async def load_agent(host, root, name, model, mode="collaboration"):
	path = root / f"{name}.yaml"
	strategy = "  por:\n    enabled: true\n    mode: por_first\n" if mode == "por" else "  react:\n    enabled: true\n"
	if mode == "external":
		strategy += "  ledger:\n    enabled: true\n"
	path.write_text(f"""name: {name}
runtime:
  max_rounds: 20
  allowed_capabilities: [file_write, file_read, agent_call]
plugins:
  builtin_tools:
    enabled: true
    load: [file_write, file_read]
  collaboration:
    enabled: true
  swarm:
    enabled: true
{strategy}""")
	await host.load_agent_template(str(path)).instantiate(models=AgentModels(default=model))


def contract(task_id, workspace, **changes):
	return TaskContract(
		scope_id="delivery",
		task_id=task_id,
		agent_name=task_id,
		objective="Deliver and independently verify real files",
		requirements=(RequirementRef(requirement_id="R1", revision=1),),
		output_schema={
			"type": "object",
			"properties": {"value": {"type": "integer"}},
			"required": ["value"],
			"additionalProperties": False,
		},
		checks=(AcceptanceCheck(check_id="delivery", verifier_id="delivery", requirement_ids=("R1",)),),
		workspace=workspace,
		**changes,
	)


def proposal(task_id, workspace):
	item = contract(task_id, workspace)
	return {
		"task_id": task_id,
		"idempotency_key": task_id,
		"agent_name": task_id,
		"objective": item.objective,
		"requirement_ids": ["R1"],
		"output_schema": item.output_schema,
		"checks": [check.model_dump(mode="json") for check in item.checks],
		"workspace": workspace.model_dump(mode="json"),
	}


async def requirement(tasks, source="Write a=2 and b=3, integrate their accepted patches and prove sum=5."):
	await tasks.requirements.create(
		RequirementRevision(
			scope_id="delivery",
			requirement_id="R1",
			revision=1,
			source_text=source,
		)
	)


def published_candidate(value):
	def submit(messages):
		ref = json.loads(next(message["content"] for message in reversed(messages) if message["role"] == "tool"))
		return candidate(value, [ref])

	return submit


async def load_delivery_agents(host, root, workspace, mode):
	barrier = asyncio.Barrier(2) if mode != "collaboration" else None
	for name, value in (("a", 2), ("b", 3)):
		await load_agent(
			host,
			root,
			name,
			DeliveryModel(
				[
					tool("file_write", {"path": f"src/{name}.txt", "content": f"{value}\n"}),
					tool("publish_task_artifact", {"content": f"{value}\n", "media_type": "text/plain"}),
					published_candidate(value),
				],
				barrier,
			),
		)
	batch = {"tasks": [proposal(name, workspace) for name in ("a", "b")]}
	if mode == "por":
		responses = [LLMResponse(message=LLMMessage(content=json.dumps(batch)))]
	elif mode == "swarm":
		responses = [tool("delegate_tasks", batch)]
	else:
		responses = [
			response
			for name in ("a", "b")
			for response in (
				tool("delegate_task", proposal(name, workspace)),
				tool("wait_task", {"task_id": name}),
			)
		]
	await load_agent(host, root, "parent", DeliveryModel([*responses, candidate(5)]), mode)
	await load_agent(
		host,
		root,
		"integration",
		DeliveryModel(
			[
				tool("file_read", {"path": "src/a.txt"}),
				tool("file_read", {"path": "src/b.txt"}),
				candidate(5),
			]
		),
	)


@pytest.mark.parametrize("mode", ["collaboration", "swarm", "por"])
async def test_durable_parent_child_delivery_and_independent_patch_integration(tmp_path, mode):
	workspace = repository_at(tmp_path)
	host, artifacts = await compose(tmp_path)
	tasks = host.tasks
	try:
		await load_delivery_agents(host, tmp_path, workspace, mode)
		await requirement(tasks)
		await tasks.submit_task(contract("parent", workspace), "parent")
		parent = await asyncio.wait_for(tasks.execute_task("parent"), 30)
		assert parent.status == "accepted", parent.model_dump_json()
		integration = contract(
			"integration", workspace.model_copy(update={"apply_dependency_patches": True}), dependencies=("a", "b")
		)
		await tasks.submit_task(integration, "integration")
		result = await tasks.execute_task("integration")
		assert result.status == "accepted", result.model_dump_json()
		assert git(tmp_path / "source", "status", "--porcelain") == ""
		assert not (tmp_path / "source/src/a.txt").exists()
		patch = result.attempts[-1].workspace.patch
		content = await artifacts.read(patch)
		assert b"+2\n" in content and b"+3\n" in content
	finally:
		await host.close()
	reopened, artifacts = await compose(tmp_path)
	try:
		tasks = reopened.tasks
		for name in ("parent", "a", "b", "integration"):
			record = await tasks.get_task(name)
			assert record.status == "accepted" and record.attempts[-1].verifications[0].passed
			assert (await tasks.get_task_events(name))[-1].status == "accepted"
		assert await artifacts.read(patch) == content
	finally:
		await reopened.close()


async def test_rejected_real_write_is_corrected_in_new_attempt_with_durable_evidence(tmp_path):
	workspace = repository_at(tmp_path)
	host, artifacts = await compose(tmp_path)
	tasks = host.tasks
	try:
		await load_agent(
			host,
			tmp_path,
			"correction",
			DeliveryModel(
				[
					response
					for value in (6, 7)
					for response in (
						tool("file_write", {"path": "src/correction.txt", "content": f"{value}\n"}),
						candidate(value),
					)
				]
			),
		)
		await requirement(tasks, "Write correction=7 and retain the rejected patch if verification fails.")
		await tasks.submit_task(contract("correction", workspace, policy=ExecutionPolicy(max_attempts=2)), "correction")
		first = await tasks.execute_task("correction")
		assert first.status == "ready" and not first.attempts[0].verifications[0].passed
		second = await tasks.execute_task("correction")
		assert second.status == "accepted" and len(second.attempts) == 2
		assert second.attempts[0] == first.attempts[0]
		assert len({attempt.workspace.root for attempt in second.attempts}) == 2
		for attempt, expected in zip(second.attempts, (6, 7), strict=True):
			assert Path(attempt.workspace.root, "src/correction.txt").read_text() == f"{expected}\n"
			assert f"+{expected}\n".encode() in await artifacts.read(attempt.workspace.patch)
			assert all(effect.status == "known" and effect.boundary == "workspace" for effect in attempt.effects)
	finally:
		await host.close()


class DurableLedger:
	"""A real external write whose acknowledgement is withheld. 真实外部写入已落盘，但暂不返回确认。"""

	def __init__(self, path, announce=False):
		self.path = path
		self.written = asyncio.Event()
		self.announce = announce

	async def append_without_acknowledgement(self, args, context):
		with self.path.open("a") as stream:
			stream.write("delivered\n")
			stream.flush()
			os.fsync(stream.fileno())
		self.written.set()
		if self.announce:
			print("effect_written", flush=True)
		await asyncio.Future()


class LedgerPlugin(BasePlugin):
	category = "capability"
	manifest = behavior_manifest("ledger")
	config_schema = config_schema([])
	required_resources = ("ledger",)
	tool_declarations = (
		ToolDeclaration(
			"external_write",
			"External write",
			"External write",
			description="Append one durable entry.",
			parameters={"type": "object", "properties": {}},
			invocation="agent",
			availability=None,
		),
	)

	def initialize(self, config, plugin_ctx):
		super().initialize(config, plugin_ctx)
		self.ledger = plugin_ctx.resources.require("ledger", DurableLedger)

	def get_tools(self):
		return [
			ToolDefinition.from_declaration(
				self.tool_declarations[0],
				ToolExecution(execute=self.ledger.append_without_acknowledgement, timeout=0),
			)
		]


async def start_external(root, *, announce=False):
	ledger = DurableLedger(root / "ledger.txt", announce)
	host, _ = await compose(root, ledger=ledger)
	await load_agent(host, root, "external", DeliveryModel([tool("external_write", {})]), "external")
	tasks = host.tasks
	await requirement(tasks, "Append delivered to the external ledger once; never repeat an unacknowledged write.")
	await tasks.submit_task(contract("external", None, policy=ExecutionPolicy(lease_seconds=1)), "external")
	return host, ledger


async def reconcile_from_host(root, *, recover):
	ledger = DurableLedger(root / "ledger.txt")
	host, _ = await compose(root, ledger=ledger)
	try:
		model = DeliveryModel([LLMResponse(message=LLMMessage(content="Host must independently inspect ledger."))])
		await load_agent(host, root, "external", model, "external")
		tasks = host.tasks
		if recover:
			record = await tasks.get_task("external")
			await asyncio.sleep(max(0, record.attempts[-1].lease_until - time.time()) + 0.05)
			recovered = await tasks.recover_tasks()
			assert [record.contract.task_id for record in recovered] == ["external"]
		record = await tasks.get_task("external")
		assert record.status == "blocked" and record.attempts[-1].settlement == "outcome_unknown"
		assert len(record.attempts) == 1 and len(record.attempts[-1].effects) == 1
		assert record.attempts[-1].effects[0].status != "known"
		if recover:
			assert record.reconciliation_runs[-1].status == "no_conclusion"
		assert ledger.path.read_text() == "delivered\n"
		settled = await tasks.reconcile_effects(
			"external", expected_version=record.state_version, resolution=EffectResolution.STOP_WITH_KNOWN_EFFECTS
		)
		assert settled.status == ("cancelled" if record.cancellation_requested else "failed")
		assert settled.attempts[-1].settlement == "known"
		assert (await tasks.execute_task("external")) == settled
		assert ledger.path.read_text() == "delivered\n"
	finally:
		await host.close()


async def test_cancel_after_external_write_survives_restart_without_duplicate_side_effect(tmp_path):
	repository_at(tmp_path)
	host, ledger = await start_external(tmp_path)
	tasks = host.tasks
	operation = asyncio.create_task(tasks.execute_task("external"))
	try:
		await asyncio.wait_for(ledger.written.wait(), 10)
		record = await tasks.get_task("external")
		assert record.status == "running"
		await tasks.cancel_task(
			"external", expected_version=record.state_version, reason="Host cancelled after dispatch"
		)
		result = await asyncio.wait_for(operation, 10)
		assert result.status == "blocked" and result.cancellation_requested
		assert ledger.path.read_text() == "delivered\n"
	finally:
		await host.close()
	await reconcile_from_host(tmp_path, recover=False)


async def test_process_death_after_external_write_recovers_sqlite_and_requires_host_evidence(tmp_path):
	repository_at(tmp_path)
	environment = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
	process = await asyncio.create_subprocess_exec(
		sys.executable,
		str(Path(__file__).resolve()),
		str(tmp_path),
		stdout=asyncio.subprocess.PIPE,
		stderr=asyncio.subprocess.PIPE,
		env=environment,
	)
	try:
		line = await asyncio.wait_for(process.stdout.readline(), 10)
		assert line == b"effect_written\n", (line, await process.stderr.read())
		process.kill()
		await asyncio.wait_for(process.wait(), 10)
		assert process.returncode != 0
	finally:
		if process.returncode is None:
			process.kill()
			await process.wait()
	await reconcile_from_host(tmp_path, recover=True)


async def crash_worker(root):
	host, _ = await start_external(root, announce=True)
	try:
		await host.tasks.execute_task("external")
	finally:
		await host.close()


if __name__ == "__main__":
	asyncio.run(crash_worker(Path(sys.argv[1])))

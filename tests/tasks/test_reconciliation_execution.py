"""Actual model requests and approval flow for reconciliation. 核对的实际模型请求和审批链路。"""

import asyncio
import json
from copy import deepcopy
from dataclasses import replace

import pytest

from axc_agent_engine.bundles.builtin import CollaborationPlugin, HumanInTheLoopPlugin, ReActPlugin
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.run_request import RunOptions
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.host import (
	EffectObservation,
	InteractionChannel,
	ReconciliationEvidence,
	ReconciliationRecord,
	ReconciliationRun,
	TaskConflictError,
	ToolObservation,
)
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
from axc_agent_engine.plugins.runtime.task_runtime.contracts import TASKS
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import bind_task
from axc_agent_engine.plugins.runtime.task_runtime.domain.context_encoding import decode_context
from axc_agent_engine.plugins.runtime.task_runtime.domain.reconciliation_run import RECONCILIATION_PROMPT_PREFIX
from axc_agent_engine.plugins.runtime.task_runtime.domain.reconciliation_tool import reconciliation_tool
from axc_agent_engine.plugins.runtime.task_runtime.domain.tool_context import PERSISTENT_TOOL_RESULTS_PREFIX
from axc_agent_engine.plugins.runtime.task_runtime.models import ExecutionPolicy
from axc_agent_engine.plugins.runtime.task_runtime.plugin import task_runtime_plugin
from axc_agent_engine.plugins.runtime.tool_runtime.tools.registry import ToolRegistry
from tests.engine.test_engine_task_lifecycle import SequenceLLMProvider, _response
from tests.host import host_engine
from tests.interaction_fixtures import interaction_channel, no_interaction
from tests.manifests import behavior_manifest
from tests.task_fixtures import contract
from tests.tasks.test_model_reconciliation import block_child, observe, proposal, setup_tree
from tests.tasks.test_runtime import resources
from tests.tool_host import host_tool_calls as execute_tool_calls
from tests.tooling import declared_tool


class ExternalProbe(BasePlugin):
	category = "capability"
	manifest = behavior_manifest("external_probe", name="外部状态测试")
	config_schema = config_schema([])
	tool_declarations = (
		ToolDeclaration(
			"external_write",
			"写入",
			"External write",
			description="Write a durable external value.",
			parameters={"type": "object", "properties": {}},
			invocation="agent",
			availability=None,
		),
		ToolDeclaration(
			"external_read",
			"读取",
			"External read",
			description="Read the actual external value without modifying it.",
			parameters={"type": "object", "properties": {}},
			invocation="agent",
			availability=None,
		),
	)
	capability_declarations = ()


class ReconcileModel(SequenceLLMProvider):
	def __init__(self, applied, conclude=True):
		super().__init__([])
		self.applied, self.conclude = applied, conclude
		self.normal_round = 0
		self.root_calls = []

	async def chat(self, messages, tools=None, **kwargs):
		self.calls.append(deepcopy(messages))
		prompt = next(
			(
				m["content"]
				for m in messages
				if isinstance(m.get("content"), str) and m["content"].startswith(RECONCILIATION_PROMPT_PREFIX)
			),
			None,
		)
		if prompt is None:
			self.normal_round += 1
			return (
				tool_response("write", "external_write", {"value": "delivery"})
				if self.normal_round == 1
				else _response("done")
			)
		self.root_calls.append(deepcopy(messages))
		assert {t["function"]["name"] for t in tools} <= {
			"external_read",
			"inspect_task",
			"agent_list",
			"reconcile_task",
		}
		assert "submit_task_result" not in {t["function"]["name"] for t in tools}
		if not self.conclude:
			return _response("No supported conclusion")
		if len(self.root_calls) == 1:
			return tool_response("read", "external_read", {})
		task = json.loads(prompt[len(RECONCILIATION_PROMPT_PREFIX) :])["task"]
		protected = next(
			m["content"]
			for m in messages
			if isinstance(m.get("content"), str) and m["content"].startswith(PERSISTENT_TOOL_RESULTS_PREFIX)
		)
		receipt = next(
			item["value"]
			for item in decode_context(json.loads(protected[len(PERSISTENT_TOOL_RESULTS_PREFIX) :]))["records"]
			if item["value"].get("tool_call_id") == "read"
		)
		return tool_response(
			"reconcile",
			"reconcile_task",
			{
				"task_id": task["contract"]["task_id"],
				"expected_version": receipt["state_version"],
				"resolution": "stop_with_known_effects" if self.applied else "safe_to_retry",
				"evidence": [{"tool_call_id": "read", "finding": "External read confirms actual state"}],
				"effects": [
					{"effect_id": item["effect_id"], "observed": "applied" if self.applied else "not_applied"}
					for item in task["unknown_writes"]
				],
			},
		)


def tool_response(call_id, name, arguments):
	return _response(
		tool_calls=[
			{
				"id": call_id,
				"type": "function",
				"function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
			}
		]
	)


async def root_engine(service, tmp_path, monkeypatch, applied, conclude):
	state = []

	async def write(args, context):
		if applied:
			state.append(args["value"])
		return ToolOutput.error("Connection lost after dispatch")

	async def read(args, context):
		return ToolOutput.json_output({"actual_values": list(state)})

	def tools(self):
		return [
			ToolDefinition.from_declaration(
				d,
				ToolExecution(
					execute=read if d.name == "external_read" else write,
					is_read_only=d.name == "external_read",
				),
			)
			for d in self.tool_declarations
		]

	monkeypatch.setattr(ExternalProbe, "get_tools", tools)
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, ExternalProbe, CollaborationPlugin])
	engine = host_engine(runtime_plugins=(task_runtime_plugin(resources(service.store)),), plugin_registry=registry)
	model = ReconcileModel(applied, conclude)
	path = tmp_path / "worker.yaml"
	path.write_text(
		"name: worker\nruntime:\n  max_rounds: 6\n  allowed_capabilities: [task_reconcile, agent_call]\n"
		"plugins:\n  react: {enabled: true}\n  external_probe: {enabled: true}\n  collaboration: {enabled: true}\n"
	)
	await engine.load_agent_template(path).instantiate(models=AgentModels(default=model))
	await engine.capabilities.require(TASKS).submit_task(contract(policy=ExecutionPolicy(max_attempts=2)), "root")
	return engine, model, state


@pytest.mark.parametrize("applied", [False, True])
async def test_root_reconciliation_uses_actual_request_and_distinct_run(service, tmp_path, monkeypatch, applied):
	engine, model, state = await root_engine(service, tmp_path, monkeypatch, applied, True)
	try:
		with pytest.raises(TaskConflictError, match="no result submitted"):
			await asyncio.wait_for(engine.tasks.execute_task("task"), 5)
		record = await engine.tasks.get_task("task")
		assert record.status == ("failed" if applied else "ready")
		assert state == (["delivery"] if applied else [])
		assert len(record.attempts) == 1 and len(record.reconciliation_runs) == 1
		run: ReconciliationRun = record.reconciliation_runs[0]
		assert run.status == "completed" and run.run_id != record.attempts[0].run_id
		reconciliation: ReconciliationRecord = record.attempts[0].reconciliation
		assert reconciliation.reconciled_by_attempt_id == run.run_id
		evidence: ReconciliationEvidence = reconciliation.evidence[0]
		observation: EffectObservation = reconciliation.effects[0]
		assert evidence.finding and observation.observed == ("applied" if applied else "not_applied")
		assert len(model.root_calls) == 2 and model.normal_round == 2
		assert record.attempts[0].effects[0].arguments == {"value": "delivery"}
		assert record.attempts[0].effects[0].partial_result["is_error"] is True
		assert any(
			e.reconciliation_run_id == run.run_id
			for e in await engine.capabilities.require(TASKS).get_task_events("task")
		)
	finally:
		await engine.close()


async def test_root_without_conclusion_remains_blocked_and_never_relaunches(service, tmp_path, monkeypatch):
	engine, model, _ = await root_engine(service, tmp_path, monkeypatch, True, False)
	try:
		with pytest.raises(TaskConflictError, match="no result submitted"):
			await engine.tasks.execute_task("task")
		record = await engine.tasks.get_task("task")
		assert record.status == "blocked" and record.reason == "核对运行未给出结论"
		assert record.reconciliation_runs[0].status == "no_conclusion"
		assert record.attempts[0].reconciliation_required
		await engine.capabilities.require(TASKS).execute_task("task")
		await engine.capabilities.require(TASKS).recover_tasks()
		assert len(model.root_calls) == 1
	finally:
		await engine.close()


async def call_tool(binding, ctx, registry, hitl, args, call_id):
	with bind_task(binding):
		return (
			await execute_tool_calls(
				[{"id": call_id, "name": "reconcile_task", "arguments": args}], registry, [hitl], ctx
			)
		)[0]


async def test_approval_denial_then_retry_preserves_evidence_and_request_identity(service):
	binding, lease = await setup_tree(service)
	effect = await block_child(service, lease)
	await observe(binding)
	observations: tuple[ToolObservation, ...] = await service.store.read(
		service.scope_id, lambda tx: tx.read_observations(binding.lease.task_id, binding.lease.attempt_id)
	)
	assert observations[0].success and observations[0].result == {"exists": False}
	request = (await proposal(service, effect)).model_dump(mode="json")
	ctx = ExecutionContext()
	ctx.config = replace(ctx.config, allowed_capabilities=frozenset({"task_reconcile"}))
	ctx.runtime.interaction_channel = interaction_channel()
	registry = ToolRegistry()
	registry.register(reconciliation_tool())
	hitl = HumanInTheLoopPlugin()
	hitl.initialize({"risk_threshold": "moderate", "approval_timeout": 2}, None)
	for approved in [False, True]:
		pending = asyncio.create_task(call_tool(binding, ctx, registry, hitl, request, str(approved)))
		payload = await asyncio.wait_for(anext(ctx.runtime.interaction_channel), 1)
		view = payload["reconciliation"]
		assert view["task_id"] == "child" and view["unknown_writes"][0]["arguments"] == effect.arguments
		assert view["observations"][0]["tool_name"] == "read_external"
		assert view["observations"][0]["arguments"] == {"key": "delivery"}
		ctx.runtime.interaction_channel.reply_to_request(
			payload["request_id"], reply={"approved": approved, "reason": "需要更多依据"}
		)
		result = await pending
		if not approved:
			assert not result.success and "需要更多依据" in result.error
			assert (await service.get("child")).attempts[-1].reconciliation is None
		else:
			assert result.success
			assert (await service.get("child")).attempts[-1].reconciliation.approval.request_id == payload["request_id"]
	assert (await service.get("parent")).attempts[-1].effects == ()


async def test_invalid_proposal_does_not_emit_approval(service):
	binding, lease = await setup_tree(service)
	effect = await block_child(service, lease)
	ctx = ExecutionContext()
	ctx.config = replace(ctx.config, allowed_capabilities=frozenset({"task_reconcile"}))
	ctx.runtime.interaction_channel = interaction_channel()
	registry = ToolRegistry()
	registry.register(reconciliation_tool())
	hitl = HumanInTheLoopPlugin()
	hitl.initialize({"risk_threshold": "moderate"}, None)
	before = await service.list_tasks()
	result = await call_tool(
		binding, ctx, registry, hitl, (await proposal(service, effect)).model_dump(mode="json"), "bad"
	)
	assert not result.success and "successful read-only" in result.error
	assert await no_interaction(ctx.runtime.interaction_channel)
	assert await service.list_tasks() == before


async def test_task_version_change_during_approval_is_not_recalculated(service):
	binding, lease = await setup_tree(service)
	effect = await block_child(service, lease)
	await observe(binding)
	ctx = ExecutionContext()
	ctx.config = replace(ctx.config, allowed_capabilities=frozenset({"task_reconcile"}))
	ctx.runtime.interaction_channel = interaction_channel()
	registry = ToolRegistry()
	registry.register(reconciliation_tool())
	hitl = HumanInTheLoopPlugin()
	hitl.initialize({"risk_threshold": "moderate", "approval_timeout": 2}, None)
	args = (await proposal(service, effect)).model_dump(mode="json")
	pending = asyncio.create_task(call_tool(binding, ctx, registry, hitl, args, "approve"))
	request = await asyncio.wait_for(anext(ctx.runtime.interaction_channel), 1)
	record = await service.get("child")
	await service.cancel("child", record.state_version, "stop")
	ctx.runtime.interaction_channel.reply_to_request(request["request_id"], reply={"approved": True})
	result = await pending
	assert not result.success and "version changed" in result.error
	assert (await service.get("child")).attempts[-1].reconciliation is None
	assert (await service.get("parent")).attempts[-1].effects == ()


async def test_root_run_receives_host_approval_options(service, tmp_path, monkeypatch):
	engine, model, _ = await root_engine(service, tmp_path, monkeypatch, True, True)
	await engine.close()
	identities = []
	queue = asyncio.Queue()

	def options(identity):
		identities.append(identity)
		channel = InteractionChannel()
		queue.put_nowait(channel)
		return RunOptions(interaction_channel=channel)

	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, ExternalProbe, CollaborationPlugin, HumanInTheLoopPlugin])
	engine = host_engine(
		runtime_plugins=(task_runtime_plugin(replace(resources(service.store), run_options=options)),),
		plugin_registry=registry,
	)
	path = tmp_path / "worker.yaml"
	path.write_text(
		path.read_text() + "  human_in_the_loop: {enabled: true, risk_threshold: moderate, ask_human: false}\n"
	)
	await engine.load_agent_template(path).instantiate(models=AgentModels(default=model))
	try:
		pending = asyncio.create_task(engine.capabilities.require(TASKS).execute_task("task"))
		normal = await asyncio.wait_for(queue.get(), 2)
		assert await anext(normal) == {"type": "run_closed"}
		channel = await asyncio.wait_for(queue.get(), 2)
		request = await anext(channel)
		assert request["tool_name"] == "reconcile_task" and request["reconciliation"]["task_id"] == "task"
		channel.reply_to_request(request["request_id"], reply={"approved": True})
		with pytest.raises(TaskConflictError, match="no result submitted"):
			await asyncio.wait_for(pending, 3)
		record = await engine.tasks.get_task("task")
		assert await anext(channel) == {"type": "run_closed"}
		assert all(item.root_task_id == "task" for item in identities)
		assert [item.kind for item in identities] == ["execution", "reconciliation"]
		assert identities[-1].run_id == record.reconciliation_runs[0].run_id
		assert record.attempts[-1].reconciliation.approval.request_id == request["request_id"]
	finally:
		await engine.close()


def test_root_registry_blocks_late_writes_and_reserved_tool_replacement():
	base = ToolRegistry()
	root = base.read_only_overlay(reconciliation_tool(root=True))
	write = declared_tool(name="late_write", display_name="写入", description="Write", is_read_only=False)
	base.register_late(write)
	assert root.get("late_write") is None
	with pytest.raises(ValueError, match="read-only"):
		root.register_late(write)
	with pytest.raises(ValueError, match="reserved"):
		root.register_late(reconciliation_tool(root=True))


async def test_reconciliation_capability_is_checked_before_approval(service):
	binding, lease = await setup_tree(service)
	effect = await block_child(service, lease)
	await observe(binding)
	ctx = ExecutionContext()
	ctx.runtime.interaction_channel = interaction_channel()
	registry = ToolRegistry()
	registry.register(reconciliation_tool())
	hitl = HumanInTheLoopPlugin()
	hitl.initialize({"risk_threshold": "moderate"}, None)
	result = await call_tool(
		binding, ctx, registry, hitl, (await proposal(service, effect)).model_dump(mode="json"), "deny"
	)
	assert not result.success and "task_reconcile" in result.error
	assert await no_interaction(ctx.runtime.interaction_channel)
	assert (await service.get("child")).attempts[-1].reconciliation is None

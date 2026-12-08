"""Reasoning-review regressions through public hosts. 经公开宿主复现源码推理审查发现的问题。"""

import asyncio

import pytest
import yaml

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.errors import ProviderContractError, ProviderError
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.host import (
	AgentModels,
	CompressPlugin,
	GraphPlugin,
	HostServices,
	HumanInTheLoopPlugin,
	InMemoryArtifactStore,
	InMemoryAuditSink,
	InteractionChannel,
	PluginRegistry,
	ReActPlugin,
	RiskGuardPlugin,
	RunOptions,
	SafetyPlugin,
	TracingPlugin,
	create_host,
)
from axc_agent_engine.plugins.general.context.graph.host import InMemoryGraphStore
from tests.docs.models import ScriptedModel, tool
from tests.manifests import behavior_manifest


class ReviewTool(BasePlugin):
	category = "capability"
	manifest = behavior_manifest("review_tool")
	config_schema = config_schema([])
	required_resources = ("review.execute",)
	tool_declarations = (
		ToolDeclaration(
			"review_read",
			"Review read",
			"Review read",
			description="Read review evidence.",
			parameters={"type": "object", "properties": {"kind": {"type": "string"}}},
			invocation="agent",
			availability=None,
		),
	)

	def initialize(self, config, context):
		self.execute = context.resources.require("review.execute")

	def get_tools(self):
		return [
			ToolDefinition.from_declaration(
				self.tool_declarations[0], ToolExecution(execute=self.execute, is_read_only=True)
			)
		]


def compose(tmp_path, plugins, resources=None, services=None):
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, ReviewTool, *[kind for kind, _ in plugins]])
	path = tmp_path / "agent.yaml"
	path.write_text(
		yaml.safe_dump(
			{
				"name": "review",
				"runtime": {
					"allowed_capabilities": [
						"graph_read",
						"graph_write",
						"memory_read",
						"memory_write",
						"memory_delete",
					]
				},
				"plugins": {
					"react": {"enabled": True},
					"review_tool": {"enabled": True},
					**{kind.name: {"enabled": True, **config} for kind, config in plugins},
				},
			}
		)
	)
	host = create_host(plugin_registry=registry, resources=resources, services=services)
	return host, host.load_agent_template(path)


@pytest.mark.parametrize("approved", [True, False])
async def test_custom_risk_reaches_approval_policy_and_audit_without_cross_call_leak(tmp_path, approved):
	executed, spans = [], []

	async def execute(args, context):
		executed.append(args["kind"])
		return ToolOutput.text(args["kind"])

	audit = InMemoryAuditSink()
	rule = {"tool_pattern": "review_read", "arg_name": "kind", "arg_pattern": "private", "escalate_to": "dangerous"}
	host, template = compose(
		tmp_path,
		[
			(RiskGuardPlugin, {"rules": [rule]}),
			(HumanInTheLoopPlugin, {"ask_human": False}),
			(TracingPlugin, {"output": "callback"}),
		],
		{"review.execute": execute, "tracing.exporter": spans.append},
		HostServices(audit_sink=audit),
	)
	model = ScriptedModel(
		[
			[tool("review_read", {"kind": "private"}, "private"), tool("review_read", {"kind": "public"}, "public")],
			"done",
		]
	)
	channel = InteractionChannel()
	try:
		agent = await template.instantiate(models=AgentModels(default=model))
		operation = asyncio.create_task(agent.run("read both", options=RunOptions(interaction_channel=channel)))
		request = await asyncio.wait_for(anext(channel), 3)
		assert request["risk_level"] == "dangerous" and request["arguments"]["kind"] == "private"
		channel.reply_to_request(request["request_id"], reply={"approved": approved})
		assert await operation == "done"
		assert set(executed) == ({"public", "private"} if approved else {"public"})
		assert [event["type"] async for event in channel] == ["run_closed"]
		model.replies.extend([[tool("review_read", {"kind": "public"}, "again")], "done again"])
		assert await agent.run("read public again") == "done again"
		rows = [span for span in spans if span["type"] == "tool_call"]
		assert {row["tool_call_id"]: row["risk_level"] for row in rows} == {
			"private": "dangerous",
			"public": "safe",
			"again": "safe",
		}
		started = await audit.list_events("tool_call_started")
		assert all(row.risk_level == ("dangerous" if row.tool_call_id == "private" else "safe") for row in started)
	finally:
		await host.close()
	assert not model.closed


@pytest.mark.parametrize("view", ["content", "llm_view", "durable_summary"])
async def test_pii_is_removed_from_actual_model_input_and_externalized_content(tmp_path, view):
	phone = "13912345678"
	spans = []
	audit = InMemoryAuditSink()
	output = ToolOutput.json_output({"nested": [{"phone": phone}], "raw": "x" * 1000})
	if view == "llm_view":
		output.llm_view = phone
	elif view == "durable_summary":
		output.metadata["durable_summary"] = phone

	async def execute(args, context):
		return output

	store = InMemoryArtifactStore()
	host, template = compose(
		tmp_path,
		[
			(SafetyPlugin, {"pii_masking": True}),
			(TracingPlugin, {"output": "callback", "include_result": True}),
			(
				CompressPlugin,
				{
					"summary": {"enabled": False},
					"recall": {"enabled": False},
					"tool_result": {"artifact_threshold_tokens": 10},
				},
			),
		],
		{"review.execute": execute, "tracing.exporter": spans.append},
		HostServices(artifact_store=store, audit_sink=audit),
	)
	model = ScriptedModel([[tool("review_read", {})], "done"])
	try:
		agent = await template.instantiate(models=AgentModels(default=model))
		assert await agent.run("read") == "done"
		model_tools = [message for message in model.requests[-1][0] if message["role"] == "tool"]
		assert phone not in str(model_tools)
		assert phone not in str(spans)
		assert "139****5678" in str(model_tools)
		if view != "content":
			assert "xxxxxxxxxx" not in str(model_tools)
		assert output.content["nested"][0]["phone"] == phone
	finally:
		await host.close()
	assert not model.closed


async def test_graph_search_gives_the_model_records_and_rejects_overlong_writes(tmp_path):
	store = InMemoryGraphStore()
	entity = store.upsert_entity("Alice", description="Maintains the index")
	store.upsert_relation("Alice", "Acme", "WORKS_AT")

	async def execute(args, context):
		return ToolOutput.text("unused")

	host, template = compose(tmp_path, [(GraphPlugin, {"max_name_length": 5})], {"review.execute": execute})
	model = ScriptedModel(
		[
			[tool("graph_search", {"query": "Alice"})],
			[tool("graph_upsert_entity", {"name": "TooLongName"}, "long")],
			"done",
		]
	)
	try:
		agent = await template.instantiate(models=AgentModels(default=model), mounts={"graph.store": store})
		assert await agent.run("Acme") == "done"
		messages = model.requests[1][0]
		result = next(message["content"] for message in messages if message["role"] == "tool")
		assert entity["id"] in result and "Maintains the index" in result and "WORKS_AT" in result
		assert store.entity_count() == 2
		assert "configured limit" in str(model.requests[-1][0])
	finally:
		await host.close()
	assert store.get_entity(entity["id"]) is not None


async def test_safety_rejects_masking_protected_evidence_before_mutation():
	plugin = SafetyPlugin()
	plugin.initialize({"pii_masking": True})
	output = ToolOutput(content={"phone": "13912345678"}, context_records={"record": {"id": "one"}})
	with pytest.raises(ProviderContractError, match="protected context"):
		await plugin.post_tool_call(result=output)
	assert output.content["phone"] == "13912345678"


async def test_tracing_closes_failed_model_span_with_its_execution(tmp_path):
	spans = []

	async def execute(args, context):
		return ToolOutput.text("unused")

	class FailingModel(ScriptedModel):
		async def chat(self, messages, tools=None, **options):
			raise RuntimeError("provider unavailable")

	host, template = compose(
		tmp_path,
		[(TracingPlugin, {"output": "callback"})],
		{"review.execute": execute, "tracing.exporter": spans.append},
	)
	try:
		agent = await template.instantiate(models=AgentModels(default=FailingModel([])))
		with pytest.raises(ProviderError, match="provider unavailable"):
			await agent.run("read")
	finally:
		await host.close()
	root = next(row for row in spans if row["type"] == "execution")
	model = next(row for row in spans if row["type"] == "llm_call")
	assert not model["success"] and model["end_time"] <= root["end_time"]
	assert model["span_id"] in root["children"]


@pytest.mark.parametrize("operation", ["add", "delete"])
async def test_failed_memory_write_can_be_retried_on_same_agent(tmp_path, operation):
	from axc_agent_engine.host import InMemoryKVStore, MemoryPlugin

	class FailOnceStore(InMemoryKVStore):
		fail = True

		async def set_value(self, key, value):
			if operation == "add" and key.startswith("memory:") and self.fail:
				self.fail = False
				raise RuntimeError("memory disk unavailable")
			await super().set_value(key, value)

		async def delete_value(self, key):
			if operation == "delete" and key.startswith("memory:") and self.fail:
				self.fail = False
				raise RuntimeError("memory disk unavailable")
			await super().delete_value(key)

	async def execute(args, context):
		return ToolOutput.text("unused")

	store = FailOnceStore()
	key = "memory:default:known"
	if operation == "delete":
		await store.set_value(
			key,
			{
				"id": "known",
				"layer": "lesson",
				"content": "Remember the retry contract",
				"created_at": "2026-12-05T00:00:00+00:00",
			},
		)
	host, template = compose(
		tmp_path,
		[(MemoryPlugin, {"auto_extract": False, "scope_keys": []})],
		{"review.execute": execute},
		HostServices(kv_store=store),
	)
	call = (
		("memory_add", {"content": "Remember the retry contract"})
		if operation == "add"
		else ("memory_delete", {"id": "known"})
	)
	model = ScriptedModel([[tool(*call, identifier="first")], [tool(*call, identifier="retry")], "done"])
	try:
		agent = await template.instantiate(models=AgentModels(default=model))
		with pytest.raises(ProviderError, match="memory disk unavailable"):
			await agent.run("first write")
		assert len(await store.list_keys("memory:")) == (0 if operation == "add" else 1)
		assert await agent.run("retry a failed write") == "done"
		outputs = [message["content"] for message in model.requests[-1][0] if message["role"] == "tool"]
		assert '"status": "ok"' in outputs[-1] if operation == "add" else '"deleted": true' in outputs[-1]
		assert len(await store.list_keys("memory:")) == (1 if operation == "add" else 0)
	finally:
		await host.close()


async def test_failed_memory_access_write_reloads_persisted_counts_before_retry(tmp_path):
	from axc_agent_engine.host import InMemoryKVStore, MemoryPlugin

	class AccessStore(InMemoryKVStore):
		fail = False

		async def set_value(self, key, value):
			if self.fail and key.startswith("memory:"):
				self.fail = False
				raise RuntimeError("access write failed")
			await super().set_value(key, value)

	async def execute(args, context):
		return ToolOutput.text("unused")

	store = AccessStore()
	key = "memory:default:known"
	await store.set_value(
		key,
		{
			"id": "known",
			"layer": "lesson",
			"content": "Remember the retry contract",
			"created_at": "2026-12-05T00:00:00+00:00",
			"access_count": 0,
		},
	)
	store.fail = True
	host, template = compose(
		tmp_path,
		[(MemoryPlugin, {"auto_extract": False, "scope_keys": []})],
		{"review.execute": execute},
		HostServices(kv_store=store),
	)
	model = ScriptedModel(
		[
			[tool("memory_search", {"query": "retry"}, "first")],
			[tool("memory_search", {"query": "retry"}, "retry")],
			"done",
		]
	)
	try:
		agent = await template.instantiate(models=AgentModels(default=model))
		with pytest.raises(ProviderError, match="access write failed"):
			await agent.run("remember")
		assert (await store.get_value(key))["access_count"] == 0
		assert await agent.run("retry") == "done"
		assert (await store.get_value(key))["access_count"] == 2
	finally:
		await host.close()


@pytest.mark.parametrize(
	"name,config",
	[
		("memory", {"decay_half_life": 0}),
		("memory", {"context_budget": -1}),
		("memory", {"dedup_threshold": 2}),
		("memory", {"ttl_days": -1}),
		("repetition_guard", {"rules": [{}]}),
		("repetition_guard", {"rules": [{"type": "same_tool", "limit": -1}]}),
		("repetition_guard", {"tool_overrides": {"read": {"same_call": -1}}}),
	],
)
async def test_invalid_memory_and_repetition_configuration_fails_at_composition(tmp_path, name, config):
	from axc_agent_engine.host import ConfigError, MemoryPlugin, PluginInitError, RepetitionGuardPlugin

	async def execute(args, context):
		return ToolOutput.text("unused")

	plugin = MemoryPlugin if name == "memory" else RepetitionGuardPlugin
	host, template = compose(tmp_path, [(plugin, config)], {"review.execute": execute})
	model = ScriptedModel([])
	try:
		with pytest.raises((ConfigError, PluginInitError)):
			await template.instantiate(models=AgentModels(default=model))
		assert model.requests == [] and not model.closed
	finally:
		await host.close()

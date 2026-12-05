"""Use plugin host APIs through complete Agent execution. 通过完整 Agent 执行使用插件宿主接口。"""

import importlib.util
import json
from pathlib import Path

import pytest

from axc_agent_engine.host import (
	AgentModels,
	GraphPlugin,
	PluginRegistry,
	ReActPlugin,
	RunOptions,
	SessionsPlugin,
	create_host,
)
from axc_agent_engine.plugins.general.context.graph.host import (
	GraphConfig,
	GraphSearchResult,
	GraphService,
	GraphStore,
	GraphWriteRejected,
	InMemoryGraphStore,
)
from axc_agent_engine.plugins.general.coordination.sessions.host import (
	SessionCaller,
	SessionService,
	build_notice_id,
	decide_notice_delivery,
	format_completion_notice,
)
from tests.plugin_inventory import discover_plugins
from tests.plugins.sessions_fake import FakeSessionService
from tests.plugins.test_sessions_integration import ScriptedProvider, _response, _tool_call


class ProtocolStore:
	"""Expose only the storage contract, without backend dictionaries. 仅公开存储契约，不公开后端字典。"""

	def __init__(self):
		store = InMemoryGraphStore()
		self.upsert_entity = store.upsert_entity
		self.upsert_relation = store.upsert_relation
		self.get_entity = store.get_entity
		self.find_entity = store.find_entity
		self.get_relation = store.get_relation
		self.list_entities = store.list_entities
		self.list_relations = store.list_relations
		self.delete_entity = store.delete_entity
		self.delete_relation = store.delete_relation
		self.search = store.search
		self.entity_count = store.entity_count
		self.relation_count = store.relation_count


async def _load(tmp_path, plugin, resource, capabilities, model):
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, plugin])
	host = create_host(plugin_registry=registry)
	path = tmp_path / "agent.yaml"
	path.write_text(
		f"name: worker\nruntime:\n  allowed_capabilities: {json.dumps(capabilities)}\n"
		f"plugins:\n  react: {{enabled: true}}\n  {plugin.name}: {{enabled: true}}\n"
	)
	agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=model), mounts=resource)
	return host, agent


def test_graph_identifiers_survive_delete_and_insert():
	store = InMemoryGraphStore()
	alice = store.upsert_entity("Alice")
	bob = store.upsert_entity("Bob")
	link = store.upsert_relation("Bob", "Team", "MEMBER")
	assert store.delete_entity(alice["id"])
	carol = store.upsert_entity("Carol")
	assert carol["id"] not in {alice["id"], bob["id"], link["target_id"]}
	assert store.get_entity(bob["id"])["name"] == "Bob"
	assert store.get_relation(link["id"])["source_name"] == "Bob"
	second = store.upsert_relation("Carol", "Team", "MEMBER")
	assert store.delete_relation(link["id"])
	third = store.upsert_relation("Bob", "Carol", "KNOWS")
	assert len({link["id"], second["id"], third["id"]}) == 3
	assert store.get_relation(second["id"])["source_name"] == "Carol"
	assert store.entity_count() == 3 and store.relation_count() == 2
	results = store.search("Bob")
	assert isinstance(results[0], GraphSearchResult)
	assert results[0].entity["id"] == bob["id"]
	assert results[0].relations[0]["target_name"] == "Carol"


def test_public_graph_write_rejection_preserves_existing_records():
	store = ProtocolStore()
	store.upsert_entity("Existing")
	service = GraphService(GraphConfig(denied_entity_types=frozenset({"secret"})), store)
	with pytest.raises(GraphWriteRejected, match="is denied"):
		service.upsert_entity({"name": "Denied", "entity_type": "secret"})
	with pytest.raises(GraphWriteRejected, match="不能为空"):
		service.upsert_relation({"source": "", "target": "Must not create"})
	assert store.entity_count() == 1 and store.relation_count() == 0
	assert store.list_entities()[0]["name"] == "Existing"


async def test_protocol_only_store_counts_enforce_agent_capacity(tmp_path):
	store = ProtocolStore()
	assert isinstance(store, GraphStore)
	assert not hasattr(store, "entities") and not hasattr(store, "relations")
	store.upsert_relation("Alice", "Acme")
	service = GraphService(GraphConfig(max_entities=1, max_relations=1), store)
	assert service.entity_count() == 2 and service.relation_count() == 1
	model = ScriptedProvider(
		[_response(tool_calls=[_tool_call("graph_upsert_entity", {"name": "Denied"})]), _response("done")]
	)
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, GraphPlugin])
	host = create_host(plugin_registry=registry)
	path = tmp_path / "limited.yaml"
	path.write_text(
		"name: limited\nruntime: {allowed_capabilities: [graph_write]}\n"
		"plugins:\n  react: {enabled: true}\n  graph: {enabled: true, max_entities: 1}\n"
	)
	try:
		agent = await host.load_agent_template(path).instantiate(
			models=AgentModels(default=model), mounts={"graph.store": store}
		)
		assert await agent.run("insert beyond capacity") == "done"
		assert store.entity_count() == 2 and not store.search("Denied")
		tool_messages = [message["content"] for message in model.calls[-1] if message["role"] == "tool"]
		assert any("实体数量超过限制" in content for content in tool_messages)
	finally:
		await host.close()


async def test_graph_host_store_is_used_by_agent_and_survives_close(tmp_path):
	store = InMemoryGraphStore()
	assert isinstance(store, GraphStore)
	model = ScriptedProvider(
		[
			_response(tool_calls=[_tool_call("graph_upsert_relation", {"source": "Alice", "target": "Acme"})]),
			_response("done"),
		]
	)
	host, agent = await _load(tmp_path, GraphPlugin, {"graph.store": store}, ["graph_read", "graph_write"], model)
	try:
		assert await agent.run("record a relationship") == "done"
		assert store.list_relations()[0]["source_name"] == "Alice"
		assert any(message["role"] == "tool" for message in model.calls[-1])
	finally:
		await host.close()
	service = GraphService(GraphConfig(), store)
	payload, _ = service.search("Alice", 1, 5)
	assert payload["results"][0]["relations"][0]["target_name"] == "Acme"
	service.upsert_entity({"name": "Still owned by host"})
	assert len(store.list_entities()) == 3


async def test_sessions_host_service_and_notice_delivery_after_agent_closes(tmp_path):
	service = FakeSessionService()
	assert isinstance(service, SessionService)
	model = ScriptedProvider(
		[
			_response(tool_calls=[_tool_call("session_send", {"session_id": "s2", "text": "continue"})]),
			_response("done"),
		]
	)
	host, agent = await _load(tmp_path, SessionsPlugin, {"sessions.service": service}, ["session_operate"], model)
	try:
		assert await agent.run("send", session_id="origin", options=RunOptions(metadata={"user_id": "u1"})) == "done"
		assert service.sent and "continue" in service.sent[0][1]
	finally:
		await host.close()
	caller = SessionCaller("origin", "worker").to_dict()
	assert await service.read(caller, "s2", None, 1)
	notice = format_completion_notice(title="Follow-up", agent_name="worker", status="done", last_reply="saved")
	path = tmp_path / "notice.json"
	path.write_text(json.dumps({"id": build_notice_id("s2", "run2"), "text": notice}))
	assert json.loads(path.read_text())["id"] == "notice:s2:run2"
	assert decide_notice_delivery(caller_state="running", auto_wakeups=1, max_wakeups=2) == "inject"
	assert decide_notice_delivery(caller_state="idle", auto_wakeups=2, max_wakeups=2) == "hold"


def test_notice_ids_preserve_distinct_host_deliveries(tmp_path):
	identities = [("tenant:a", "run"), ("tenant", "a:run"), ("tenant%3Aa", "run"), ("客户", "run/1")]
	notices = {}
	for session_id, run_id in identities:
		notices[build_notice_id(session_id, run_id)] = {"session": session_id, "run": run_id}
	path = tmp_path / "notices.json"
	path.write_text(json.dumps(notices))
	reloaded = json.loads(path.read_text())
	assert len(reloaded) == len(identities)
	for session_id, run_id in identities:
		assert reloaded[build_notice_id(session_id, run_id)] == {"session": session_id, "run": run_id}
	assert build_notice_id("simple", "run-1") == "notice:simple:run-1"


@pytest.mark.parametrize(
	"module", ["sessions.protocol", "sessions.notices", "graph.support", "graph.config", "graph.service"]
)
def test_replaced_plugin_modules_are_removed(module):
	plugin, internal = module.split(".", 1)
	root = Path(__file__).resolve().parents[2] / "axc_agent_engine/plugins"
	packages = {package.entries[0].package_id: package for package in discover_plugins(root)}
	assert importlib.util.find_spec(f"{packages[plugin].module}.{internal}") is None


def test_host_graph_context_preserves_incoming_relation_direction():
	store = InMemoryGraphStore()
	store.upsert_relation("Alice", "Acme", "WORKS_AT")
	service = GraphService(GraphConfig(), store)
	assert "Alice --[WORKS_AT]--> Acme" in service.inject_context("Acme")

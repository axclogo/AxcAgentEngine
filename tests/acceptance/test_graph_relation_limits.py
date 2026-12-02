"""Relation endpoints obey shared host, tool and import limits. 关系端点遵守宿主、工具和导入共享限制。"""

import json

import pytest

from axc_agent_engine.host import AgentModels, GraphPlugin, PluginRegistry, ReActPlugin, create_host
from axc_agent_engine.plugins.general.context.graph.host import (
	GraphConfig,
	GraphService,
	GraphWriteRejected,
	InMemoryGraphStore,
)
from tests.acceptance.test_graph_sessions_host import ProtocolStore
from tests.plugins.test_sessions_integration import ScriptedProvider, _response, _tool_call


@pytest.mark.parametrize("record", [None, ["id", "name"], 1, "id name", True])
def test_source_rejects_non_object_records_with_source_and_line(tmp_path, record):
	source = tmp_path / "invalid.jsonl"
	source.write_text('\n{"id":"a","name":"Alice"}\n' + json.dumps(record) + "\n")
	store = InMemoryGraphStore()
	service = GraphService(GraphConfig(), store)
	for operation in (
		lambda: service.read_source(str(source)),
		lambda: GraphService(GraphConfig(sources=(str(source),)), store),
	):
		with pytest.raises(ValueError, match="graph record must be an object") as failure:
			operation()
		assert str(source) in str(failure.value)
		assert "'line': 3" in str(failure.value)
	assert service.load_errors == [{"source": str(source), "line": 3, "error": "graph record must be an object"}]
	assert store.entity_count() == 0 and store.relation_count() == 0
	source.write_text('{"id":"a","name":"Alice"}\n')
	GraphService(GraphConfig(sources=(str(source),)), store)
	assert store.find_entity("Alice") is not None


@pytest.mark.parametrize("source,target", [("valid", " "), (" ", "valid"), ("", "")])
def test_reference_store_rejects_empty_endpoints_before_creating_entities(source, target):
	store = InMemoryGraphStore()
	with pytest.raises(ValueError, match="entity name cannot be empty"):
		store.upsert_relation(source, target)
	assert store.entity_count() == 0 and store.relation_count() == 0


async def test_agent_relation_capacity_failure_leaves_no_endpoints(tmp_path):
	store = ProtocolStore()
	model = ScriptedProvider(
		[
			_response(tool_calls=[_tool_call("graph_upsert_relation", {"source": "Alice", "target": "Acme"})]),
			_response("done"),
		]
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
		assert await agent.run("add relationship") == "done"
		assert store.entity_count() == 0 and store.relation_count() == 0
		assert any("实体数量超过限制" in m["content"] for m in model.calls[-1] if m["role"] == "tool")
	finally:
		await host.close()


@pytest.mark.parametrize("target", ["Alice", " alice ", "ALICE"])
def test_relation_self_endpoint_and_existing_updates_fit_capacity(target):
	store = ProtocolStore()
	service = GraphService(GraphConfig(max_entities=1, max_relations=1), store)
	first = service.upsert_relation({"source": "Alice", "target": target})["relation"]
	second = service.upsert_relation({"source": "alice", "target": "Alice", "description": "updated"})["relation"]
	assert first["source_id"] == first["target_id"]
	assert second["id"] == first["id"] and second["description"] == "updated"
	assert store.entity_count() == 1 and store.relation_count() == 1
	service.upsert_entity({"name": "Alice", "aliases": ["A"]})
	assert store.find_entity("A")["id"] == first["source_id"]


def test_relation_type_policy_checks_only_new_endpoints_before_writing():
	store = ProtocolStore()
	store.upsert_entity("Alice", "person", ["A"])
	store.upsert_entity("Bob", "person")
	service = GraphService(GraphConfig(allowed_entity_types=frozenset({"person"}), max_entities=3), store)
	with pytest.raises(GraphWriteRejected, match="concept.*not allowed"):
		service.upsert_relation({"source": "A", "target": "New concept"})
	assert store.entity_count() == 2 and store.relation_count() == 0
	relation = service.upsert_relation({"source": "A", "target": "Bob"})["relation"]
	assert relation["source_name"] == "Alice" and relation["target_name"] == "Bob"
	assert store.entity_count() == 2 and store.relation_count() == 1


def test_relation_limit_rejection_does_not_create_new_entities():
	store = ProtocolStore()
	service = GraphService(GraphConfig(max_relations=1), store)
	service.upsert_relation({"source": "Alice", "target": "Bob"})
	with pytest.raises(GraphWriteRejected, match="关系数量超过限制") as failure:
		service.upsert_relation({"source": "Carol", "target": "Dan"})
	assert failure.value.code == "graph.relation_limit"
	assert store.entity_count() == 2 and store.relation_count() == 1


@pytest.mark.parametrize(
	"config", [GraphConfig(max_entities=1), GraphConfig(denied_entity_types=frozenset({"concept"}))]
)
def test_source_import_uses_same_endpoint_preflight(tmp_path, config):
	store = ProtocolStore()
	service = GraphService(config, store)
	source = tmp_path / "relations.jsonl"
	source.write_text(json.dumps({"source": "Alice", "target": "Bob", "relation_type": "KNOWS"}) + "\n")
	from dataclasses import replace

	with pytest.raises(GraphWriteRejected):
		GraphService(replace(config, sources=(str(source),)), store)
	assert store.entity_count() == 0 and store.relation_count() == 0
	assert service.status_payload()["entities"] == 0


def test_reload_at_capacity_reuses_existing_entities_and_relations(tmp_path):
	store = ProtocolStore()
	source = tmp_path / "graph.jsonl"
	items = [
		{"id": "a", "name": "Alice", "type": "person"},
		{"id": "b", "name": "Bob", "type": "person"},
		{"source_id": "a", "target_id": "b", "relation_type": "KNOWS", "source_memory_id": "memory-1"},
	]
	source.write_text("\n".join(json.dumps(item) for item in items))
	service = GraphService(
		GraphConfig(
			sources=(str(source),), max_entities=2, max_relations=1, allowed_entity_types=frozenset({"person"})
		),
		store,
	)
	service.reload_sources()
	assert store.entity_count() == 2 and store.relation_count() == 1
	assert store.list_relations()[0]["source_memory_id"] == "memory-1"
	assert not service.load_errors

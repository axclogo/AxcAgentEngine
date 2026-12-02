import pytest

pytestmark = pytest.mark.usefixtures("auxiliary_services")

from axc_agent_engine.adapters.storage.audit import InMemoryAuditSink
from axc_agent_engine.extensions import PluginContext
from axc_agent_engine.extensions.execution import ExecutionContext, ExecutionServices
from axc_agent_engine.host import MemoryPlugin
from axc_agent_engine.plugins.general.context.memory._support.graph import DefaultEntityResolver, GraphMemory
from axc_agent_engine.plugins.general.context.memory._support.service import (
	InMemoryMemoryStore,
	MemoryAttributes,
	MemoryItem,
	MemoryLayer,
	MemoryPolicy,
	MemoryService,
	SimilarityDeduplicator,
	char_similarity,
	parse_facts_response,
)
from axc_agent_engine.plugins.general.context.memory.plugin import (
	MemoryPrivacyPolicy,
	MemoryRepository,
	MemoryScopeResolver,
	_access_snapshot,
	_changed_access_ids,
	_is_negative_fact,
	_layer_counts,
	_normalize_fact_text,
	_public_memory,
)
from tests.models import scripted_text_model


def test_graph_memory_entities_relations_and_search():
	graph = GraphMemory()
	entity = graph.upsert_entity(" Alice ", "person", aliases=["A"])
	same = graph.upsert_entity("A", "person")
	assert same.id == entity.id
	assert same.mention_count == 2
	with pytest.raises(ValueError):
		graph.upsert_entity(" ")
	relation = graph.upsert_relation("Alice", "Bob", "KNOWS", "short", "m1")
	relation2 = graph.upsert_relation("Alice", "Bob", "KNOWS", "longer description", "m1")
	assert relation2.id == relation.id
	assert relation2.description == "longer description"
	matches = graph.search("Alice Bob", limit=1)
	assert matches[0]["relation_type"] == "KNOWS"
	assert graph.search("missing") == []
	resolver = DefaultEntityResolver()
	assert resolver.resolve("Alice", "organization", [], graph.entities) is None


async def test_memory_repository_scope_privacy_and_helpers():
	class Store:
		def __init__(self):
			self.values = {}

		async def list_keys(self, prefix):
			return [key for key in self.values if key.startswith(prefix)]

		async def find_value(self, key):
			return self.values.get(key)

		async def set_value(self, key, value):
			self.values[key] = value

		async def delete_value(self, key):
			self.values.pop(key, None)

	scope = MemoryScopeResolver("ns", ["tenant_id"], include_session_scope=True)
	ctx = ExecutionContext()
	ctx.state.metadata.update({"tenant_id": "t", "session_id": "s"})
	assert scope.scope_id(ctx) == "ns|tenant_id=t|session_id=s"
	assert scope.scope_id(None) == "ns"
	assert scope.key_prefix("x") == "memory:x:"

	policy = MemoryPrivacyPolicy("redact", [__import__("re").compile(r"secret")])
	assert policy.sanitize("has secret")[0] == "has [REDACTED]"
	reject = MemoryPrivacyPolicy("reject", [__import__("re").compile(r"secret")])
	assert reject.sanitize("has secret")[1]["rejected"] is True

	store = Store()
	repo = MemoryRepository(store, scope)
	await repo.save_memory(scope.scope_id(ctx), {"id": "m1", "content": "x"})
	assert await repo.get_memory(scope.scope_id(ctx), "m1")
	assert await repo.load_scope(scope.scope_id(ctx))
	await repo.persist_memories(scope.scope_id(ctx), [{"id": "m2", "content": "y"}], ["m2", "missing"])
	await repo.delete_memories(scope.scope_id(ctx), ["m1"])
	assert await repo.get_memory(scope.scope_id(ctx), "m1") is None

	before = {"m": ("old", 0)}
	after = [{"id": "m", "last_accessed_at": "new", "access_count": 1}]
	assert _changed_access_ids(before, after) == ["m"]
	assert _access_snapshot(after)["m"] == ("new", 1)
	assert _public_memory({"id": "m", "extra": "hidden"}) == {
		"id": "m",
		"layer": "",
		"content": "",
		"fact_type": "",
		"importance": 0.0,
		"confidence": 0.0,
		"source": "",
		"created_at": "",
		"last_accessed_at": "",
		"access_count": 0,
		"metadata": {},
	}
	assert _layer_counts([{"layer": "semantic"}, {"layer": "semantic"}]) == {"semantic": 2}
	assert _is_negative_fact("I do not like this")
	assert _normalize_fact_text("I do not like this") == "i do like this"


async def test_memory_plugin_loading_capacity_audit_and_extraction_paths():
	@scripted_text_model
	class LLM:
		def __init__(self, response):
			self.response = response

		async def ask(self, prompt):
			if isinstance(self.response, Exception):
				raise self.response
			return self.response

	audit = InMemoryAuditSink()
	plugin = MemoryPlugin()
	plugin.initialize(
		{"min_content_length": 3, "max_memories": 1, "auto_extract": True},
		PluginContext(kv_store=None, utility_model=None),
	)
	ctx = ExecutionContext(services=ExecutionServices(audit_sink=audit))
	ctx.state.metadata["agent_name"] = "agent"
	await plugin.on_execution_start(ctx)
	assert plugin._scope(ctx).loaded
	await plugin.on_round_end(ctx, "long enough memory", "", [])
	await plugin._scope(ctx)._add_memory("second memory", 0.2, exec_ctx=ctx)
	assert len(plugin._scope(ctx)._service.dump()) == 1
	assert (await audit.list_events())[-1].type == "memory_added"
	assert plugin._scope(ctx)._valid_extracted_fact({"content": "x", "importance": "bad"}) is False
	assert plugin._scope(ctx)._valid_extracted_fact({"content": "", "importance": 0.5}) is False
	assert plugin._scope(ctx)._ttl_expired_ids() == []
	plugin.inject_context(ctx)
	await plugin.on_execution_end(ctx, "", "")

	with_llm = MemoryPlugin()
	with_llm.initialize(
		{"min_content_length": 3},
		PluginContext(kv_store=None, utility_model=LLM('[{"content":"json fact","importance":0.9,"type":"episodic"}]')),
	)
	await with_llm.on_round_end(ExecutionContext(), "hello", "world", [])
	assert with_llm._scope(None)._service.dump()[0]["layer"] == MemoryLayer.EPISODIC

	failing = MemoryPlugin()
	failing.initialize({"min_content_length": 3}, PluginContext(kv_store=None, utility_model=LLM(RuntimeError("down"))))
	fail_ctx = ExecutionContext()
	with pytest.raises(RuntimeError, match="down"):
		await failing.on_round_end(fail_ctx, "hello", "world", [])
	assert fail_ctx.state.metadata["memory"]["stats"]["extraction_failures"] == 1

	add = next(tool for tool in plugin.get_tools() if tool.name == "memory_add")
	assert (await add.execute({"content": "x", "layer": "bad-layer"}, {"exec_ctx": ctx})).is_error


def test_memory_service_store_dedup_decay_context_and_fact_parsing_edges():
	store = InMemoryMemoryStore()
	service = MemoryService(store=store, policy=MemoryPolicy(dedup_threshold=0.5, decay_half_life_days=1))
	with pytest.raises(ValueError):
		service.add("   ")

	identity = service.add(
		content="I am a senior engineer",
		attributes=MemoryAttributes(layer=MemoryLayer.IDENTITY, importance=9, confidence=2),
	)
	semantic = service.add(
		content="Python testing knowledge", attributes=MemoryAttributes(layer=MemoryLayer.SEMANTIC, importance="bad")
	)
	episodic = service.add(content="temporary event", attributes=MemoryAttributes(layer=MemoryLayer.EPISODIC))
	lesson = service.add(content="Always verify coverage", attributes=MemoryAttributes(layer=MemoryLayer.LESSON))
	duplicate = service.add(
		content="Python testing knowledge!", attributes=MemoryAttributes(layer=MemoryLayer.SEMANTIC, importance=0.9)
	)

	assert duplicate.id == semantic.id
	assert semantic.importance == 0.9
	assert semantic.confidence <= 1.0
	assert service.retrieve("", top_k=2)
	assert service.retrieve("Python", layer=MemoryLayer.SEMANTIC, top_k=1)[0].id == semantic.id
	assert service.hybrid_search("Python", top_k=2)
	context = service.build_context("Python", budget_chars=80)
	assert "【自我认知】" in context or "【相关知识】" in context
	service.decay()
	assert identity.decay_score == 1.0
	assert lesson.decay_score == 1.0
	episodic.created_at = "1970-01-01T00:00:00+00:00"
	episodic.last_accessed_at = "1970-01-01T00:00:00+00:00"
	removed = service.remove_decayed(threshold=0.99)
	assert episodic.id in removed

	dumped = service.dump()
	service.load([*dumped, {"content": ""}])
	assert all(item.content for item in service.items)
	assert store.get_item(identity.id) is not None
	assert store.delete_item("missing") is False
	with pytest.raises(KeyError):
		store.update_item(MemoryItem(id="missing", layer="semantic", content="x"))


def test_memory_service_external_store_replace_all_path_and_custom_protocols():
	class Store:
		def __init__(self):
			self.items = {}

		def add_item(self, item):
			self.items[item.id] = item
			return item

		def get_item(self, item_id):
			return self.items.get(item_id)

		def list_items(self, layer=None):
			return [item for item in self.items.values() if not layer or item.layer == str(layer)]

		def update_item(self, item):
			self.items[item.id] = item
			return item

		def delete_item(self, item_id):
			return self.items.pop(item_id, None) is not None

	class Dedup:
		def find_duplicate(self, content, candidates, layer=None):
			return candidates[0] if candidates else None

	class Extractor:
		def extract(self, text):
			return [{"content": text, "importance": 0.7}]

	store = Store()
	service = MemoryService(store=store, deduplicator=Dedup(), fact_extractor=Extractor())
	first = service.add("first")
	second = MemoryItem(id="second", layer="semantic", content="second")
	service.items = [second]

	assert first.content == "first"
	assert service.items == [second]
	assert service.fact_extractor.extract("fact")[0]["content"] == "fact"


def test_memory_fact_parser_similarity_and_item_roundtrip_edges():
	assert parse_facts_response("[]") == []
	for invalid in (
		"",
		"no json",
		"[bad",
		'{"not":"list"}',
		'```json\n[{"content":"x","importance":0.9}]\n```',
		'[{"content":""}, "bad"]',
		'[{"content":"x","importance":9}]',
		'prefix [{"content":"x"}] suffix',
	):
		with pytest.raises(ValueError):
			parse_facts_response(invalid)
	assert char_similarity("", "x") == 0.0
	assert char_similarity("a", "a") == 1.0
	assert (
		SimilarityDeduplicator(1.0).find_duplicate("abc", [MemoryItem(id="m", layer="semantic", content="abc")]).id
		== "m"
	)
	item = MemoryItem.from_dict({"content": "x", "importance": "0.2", "confidence": "0.3", "access_count": "2"})
	assert item.content == "x"
	assert item.access_count == 2


def test_empty_custom_entity_resolver_is_used_for_graph_storage_and_retrieval():
	class ExactNameResolver(dict):
		def resolve(self, name, entity_type, aliases, entities):
			return next((entity for entity in entities.values() if entity.name == name), None)

	resolver = ExactNameResolver()
	graph = GraphMemory(resolver=resolver)
	alice = graph.upsert_entity("Alice", aliases=["A"])
	alias = graph.upsert_entity("A")
	assert graph.resolver is resolver
	assert alias.id != alice.id
	graph.upsert_relation("Alice", "A", "RELATED_TO", source_memory_id="memory")
	assert graph.search("Alice")[0]["target"] == "A"

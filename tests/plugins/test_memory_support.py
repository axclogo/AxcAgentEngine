import pytest

pytestmark = pytest.mark.usefixtures("auxiliary_services")

from axc_agent_engine.adapters.storage.audit import InMemoryAuditSink
from axc_agent_engine.extensions import PluginContext
from axc_agent_engine.extensions.execution import ExecutionContext, ExecutionServices
from axc_agent_engine.host import MemoryPlugin
from axc_agent_engine.plugins.general.context.memory._support.service import (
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
	with pytest.raises(ValueError, match="requires a utility model"):
		await plugin.on_round_end(ctx, "long enough memory", "", [])
	await plugin._scope(ctx)._add_memory("long enough memory", 0.5, exec_ctx=ctx)
	await plugin._scope(ctx)._add_memory("second memory", 0.2, exec_ctx=ctx)
	assert len(plugin._scope(ctx)._service.dump()) == 1
	assert (await audit.list_events())[-1].type == "memory_added"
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
	service = MemoryService(policy=MemoryPolicy(dedup_threshold=0.5, decay_half_life_days=1))
	with pytest.raises(ValueError):
		service.add("   ")

	identity = service.add(
		content="I am a senior engineer",
		attributes=MemoryAttributes(layer=MemoryLayer.IDENTITY, importance=0.9, confidence=1),
	)
	semantic = service.add(
		content="Python testing knowledge", attributes=MemoryAttributes(layer=MemoryLayer.SEMANTIC, importance=0.5)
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
	service.load(dumped)
	assert all(item.content for item in service.items)
	assert any(item.id == identity.id for item in service.items)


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
	original = MemoryItem(id="roundtrip", layer="semantic", content="x", importance=0.2, confidence=0.3, access_count=2)
	item = MemoryItem.from_dict(original.to_dict())
	assert item.content == "x"
	assert item.access_count == 2


@pytest.mark.parametrize("field", ["id", "layer", "content", "created_at"])
def test_loaded_memory_does_not_invent_missing_identity_or_time(field):
	record = MemoryItem(id="saved", layer="semantic", content="persisted fact").to_dict()
	del record[field]
	with pytest.raises((KeyError, TypeError)):
		MemoryService().load([record])


@pytest.mark.parametrize("importance", ["0.5", -1, 2, float("nan"), float("inf")])
def test_memory_rejects_invalid_importance_without_mutation(importance):
	service = MemoryService()
	with pytest.raises(ValueError, match="importance"):
		service.add("fact", attributes=MemoryAttributes(importance=importance))
	assert service.items == []

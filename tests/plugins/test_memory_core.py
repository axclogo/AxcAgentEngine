import pytest

pytestmark = pytest.mark.usefixtures("auxiliary_services")
from datetime import UTC, datetime, timedelta

from axc_agent_engine.plugins.general.context.memory._support import (
	InMemoryMemoryStore,
	JsonFactExtractor,
	MemoryLayer,
	MemoryService,
	SimilarityDeduplicator,
)
from axc_agent_engine.plugins.general.context.memory._support.service import (
	MemoryAttributes,
	MemoryPolicy,
	parse_facts_response,
)


def test_memory_service_builds_layered_context():
	service = MemoryService()
	service.add(
		content="The assistant is a careful engineering agent",
		attributes=MemoryAttributes(layer=MemoryLayer.IDENTITY, importance=1.0),
	)
	service.add(
		content="User prefers concise explanations",
		attributes=MemoryAttributes(layer=MemoryLayer.SEMANTIC, importance=0.9),
	)
	service.add(
		content="Avoid repeating failed migration steps",
		attributes=MemoryAttributes(layer=MemoryLayer.LESSON, importance=1.0),
	)
	context = service.build_context("preferences", budget_chars=2000)
	assert "【自我认知】" in context
	assert "【经验教训】" in context
	assert "concise" in context


def test_memory_service_removes_decayed_episodic_memory():
	service = MemoryService(policy=MemoryPolicy(decay_half_life_days=1))
	item = service.add(
		content="Old transient event", attributes=MemoryAttributes(layer=MemoryLayer.EPISODIC, importance=0.1)
	)
	item.last_accessed_at = (datetime.now(UTC) - timedelta(days=20)).isoformat()
	removed = service.remove_decayed(threshold=0.05)
	assert item.id in removed


def test_parse_json_facts_response():
	facts = parse_facts_response('[{"type":"preference","content":"User likes Python","importance":0.8}]')
	assert facts == [{"type": "preference", "content": "User likes Python", "importance": 0.8}]


def test_memory_protocol_fallback_store_and_deduplicator():
	store = InMemoryMemoryStore()
	service = MemoryService(store=store, deduplicator=SimilarityDeduplicator(threshold=0.8))
	first = service.add(
		content="User prefers compact Python examples", attributes=MemoryAttributes(layer=MemoryLayer.SEMANTIC)
	)
	second = service.add(
		content="User prefers compact Python examples.", attributes=MemoryAttributes(layer=MemoryLayer.SEMANTIC)
	)
	assert second.id == first.id
	assert store.get_item(first.id) is first
	assert JsonFactExtractor().extract('[{"content":"A","importance":1}]')[0]["content"] == "A"

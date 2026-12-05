"""Layered memory service. 分层记忆服务。"""

from __future__ import annotations

import hashlib
import math
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from axc_agent_engine.plugins.general.context.memory._support.retrieval import (
	BM25Index,
	MemoryDocument,
	RetrievalResult,
	rrf_merge,
)


class MemoryLayer(StrEnum):
	IDENTITY = "identity"
	SEMANTIC = "semantic"
	EPISODIC = "episodic"
	LESSON = "lesson"


@dataclass
class MemoryItem:
	id: str
	layer: str
	content: str
	fact_type: str = "fact"
	importance: float = 0.5
	confidence: float = 0.8
	source: str = ""
	created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
	last_accessed_at: str = ""
	access_count: int = 0
	decay_score: float = 1.0
	content_hash: str = ""
	metadata: dict[str, Any] = field(default_factory=dict)

	def __post_init__(self) -> None:
		if not self.content_hash:
			self.content_hash = hashlib.sha256(self.content.encode("utf-8")).hexdigest()

	def to_dict(self) -> dict[str, Any]:
		return {
			"id": self.id,
			"layer": self.layer,
			"content": self.content,
			"fact_type": self.fact_type,
			"importance": self.importance,
			"confidence": self.confidence,
			"source": self.source,
			"created_at": self.created_at,
			"last_accessed_at": self.last_accessed_at,
			"access_count": self.access_count,
			"decay_score": self.decay_score,
			"content_hash": self.content_hash,
			"metadata": dict(self.metadata),
		}

	@classmethod
	def from_dict(cls, data: dict[str, Any]) -> MemoryItem:
		"""Load stored identity and time without inventing replacements. 读取持久身份与时间，不伪造替代值。"""
		datetime.fromisoformat(data["created_at"])
		item = cls(**data)
		if not item.id or not item.content.strip():
			raise ValueError("Stored memory requires nonempty id and content")
		MemoryLayer(item.layer)
		return item


class SimilarityDeduplicator:
	"""Character-shingle memory deduplication. 按字符片段判重的记忆服务。"""

	def __init__(self, threshold: float = 0.85) -> None:
		self.threshold = threshold

	def find_duplicate(self, content: str, candidates: list[MemoryItem], layer: str | None = None) -> MemoryItem | None:
		for item in candidates:
			if layer and item.layer != str(layer):
				continue
			if char_similarity(content, item.content) >= self.threshold:
				return item
		return None


@dataclass(frozen=True)
class MemoryPolicy:
	"""Memory deduplication and decay behavior. 记忆去重与衰减策略。"""

	dedup_threshold: float = 0.85
	decay_half_life_days: int = 7


@dataclass(frozen=True)
class MemoryAttributes:
	"""Memory classification and strength. 记忆分类与强度。"""

	layer: str = MemoryLayer.SEMANTIC
	fact_type: str = "fact"
	importance: float = 0.5
	confidence: float = 0.8


class MemoryService:
	"""Four-layer memory with deduplication, decay, BM25 retrieval. 具有去重、衰减和 BM25 检索的四层记忆。"""

	def __init__(
		self,
		*,
		policy: MemoryPolicy | None = None,
	) -> None:
		policy = policy if policy is not None else MemoryPolicy()
		self.decay_half_life_days = policy.decay_half_life_days
		self._items: dict[str, MemoryItem] = {}
		self.deduplicator = SimilarityDeduplicator(policy.dedup_threshold)
		self._bm25: dict[str, BM25Index] = {}
		self._dirty_layers: set[str] = set()

	@property
	def items(self) -> list[MemoryItem]:
		return list(self._items.values())

	@items.setter
	def items(self, value: list[MemoryItem]) -> None:
		self._bm25.clear()
		self._dirty_layers.clear()
		self._items = {item.id: item for item in value}

	def add(
		self,
		content: str,
		*,
		source: str = "",
		metadata: dict[str, Any] | None = None,
		attributes: MemoryAttributes | None = None,
	) -> MemoryItem:
		attributes = attributes if attributes is not None else MemoryAttributes()
		content = content.strip()
		if not content:
			raise ValueError("memory content cannot be empty")
		duplicate = self.find_duplicate(content, attributes.layer)
		if duplicate:
			self.merge(duplicate, content, attributes.importance)
			return duplicate
		item = MemoryItem(
			id=str(uuid.uuid4()),
			layer=str(attributes.layer),
			content=content,
			fact_type=attributes.fact_type,
			importance=_normalize_importance(attributes.importance),
			confidence=max(0.0, min(float(attributes.confidence), 1.0)),
			source=source,
			metadata=metadata or {},
		)
		self._items[item.id] = item
		self._dirty_layers.add(item.layer)
		return item

	def merge(self, existing: MemoryItem, new_content: str, new_importance: float) -> None:
		if len(new_content) > len(existing.content):
			existing.content = new_content
			existing.content_hash = hashlib.sha256(new_content.encode("utf-8")).hexdigest()
		existing.importance = max(existing.importance, _normalize_importance(new_importance))
		existing.confidence = min(existing.confidence + 0.05, 1.0)
		existing.access_count += 1
		existing.last_accessed_at = datetime.now(UTC).isoformat()
		self._dirty_layers.add(existing.layer)

	def find_duplicate(self, content: str, layer: str | None = None) -> MemoryItem | None:
		return self.deduplicator.find_duplicate(content, self.items, layer)

	def retrieve(self, topic: str = "", layer: str | None = None, top_k: int = 5) -> list[MemoryItem]:
		candidates = [item for item in self.items if not layer or item.layer == str(layer)]
		if not candidates:
			return []
		self.decay()
		if topic:
			results = self.hybrid_search(topic, layer=layer, top_k=top_k)
			if results:
				ids = [result.id for result in results]
				by_id = {item.id: item for item in candidates}
				return [self._touch(by_id[item_id]) for item_id in ids if item_id in by_id]
		candidates.sort(key=lambda item: (item.importance, item.decay_score, item.access_count), reverse=True)
		return [self._touch(item) for item in candidates[:top_k]]

	def hybrid_search(self, query: str, layer: str | None = None, top_k: int = 10) -> list[RetrievalResult]:
		layers = [str(layer)] if layer else sorted({item.layer for item in self.items})
		merged_inputs: list[list[RetrievalResult]] = []
		for current_layer in layers:
			index = self._index_for(current_layer)
			results = index.search(query, top_k=top_k * 3)
			weighted = []
			by_id = {item.id: item for item in self.items if item.layer == current_layer}
			for result in results:
				item = by_id.get(result.id)
				if not item:
					continue
				score = result.score + 0.3 * item.importance + 0.2 * item.decay_score
				weighted.append(
					RetrievalResult(
						id=result.id,
						text=result.text,
						score=score,
						retrieval=result.retrieval,
						source=result.source,
						metadata=result.metadata,
					)
				)
			merged_inputs.append(sorted(weighted, key=lambda result: result.score, reverse=True))

		return rrf_merge(*merged_inputs, top_k=top_k) if merged_inputs else []

	def decay(self) -> None:
		now = datetime.now(UTC)
		for item in self.items:
			if item.layer in (MemoryLayer.IDENTITY, MemoryLayer.LESSON):
				item.decay_score = 1.0
				continue
			base = datetime.fromisoformat(item.last_accessed_at or item.created_at)
			days = max(0.0, (now - base).total_seconds() / 86400)
			half_life = 30 if item.layer == MemoryLayer.SEMANTIC else self.decay_half_life_days
			item.decay_score = math.pow(0.5, days / max(1, half_life))

	def remove_decayed(self, threshold: float = 0.05) -> list[str]:
		self.decay()
		removed = [
			item.id for item in self.items if item.layer == MemoryLayer.EPISODIC and item.decay_score < threshold
		]
		if removed:
			self.items = [item for item in self.items if item.id not in set(removed)]
			self._bm25.clear()
			self._dirty_layers.clear()
		return removed

	def build_context(self, topic: str = "", budget_chars: int = 4000) -> str:
		parts: list[str] = []
		remaining = budget_chars
		sections = [
			("【自我认知】", MemoryLayer.IDENTITY, 3),
			("【经验教训】", MemoryLayer.LESSON, 5),
			("【相关知识】", MemoryLayer.SEMANTIC, 5),
			("【近期相关事件】", MemoryLayer.EPISODIC, 3),
		]
		for title, layer, top_k in sections:
			items = self.retrieve(topic, layer=layer, top_k=top_k)
			if not items:
				continue
			text = title + "\n" + "\n".join(f"- {item.content}" for item in items)
			if len(text) > remaining and parts:
				continue
			parts.append(text[:remaining])
			remaining -= len(text)
			if remaining <= 0:
				break

		return "\n\n".join(parts)

	def dump(self) -> list[dict[str, Any]]:
		return [item.to_dict() for item in self.items]

	def load(self, records: list[dict[str, Any]]) -> None:
		self.items = [MemoryItem.from_dict(record) for record in records]
		self._bm25.clear()
		self._dirty_layers = {item.layer for item in self.items}

	def _index_for(self, layer: str) -> BM25Index:
		if layer not in self._bm25 or layer in self._dirty_layers:
			docs = [
				MemoryDocument(
					id=item.id, text=item.content, metadata={"layer": item.layer, "fact_type": item.fact_type}
				)
				for item in self.items
				if item.layer == layer
			]
			self._bm25[layer] = BM25Index(docs)
			self._dirty_layers.discard(layer)
		return self._bm25[layer]

	def _touch(self, item: MemoryItem) -> MemoryItem:
		item.access_count += 1
		item.last_accessed_at = datetime.now(UTC).isoformat()
		return item


class _ExtractedFact(BaseModel):
	model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
	type: str = "fact"
	content: str = Field(min_length=1, pattern=r"\S")
	importance: float = Field(default=0.5, ge=0, le=1)


_FACT_RESPONSE = TypeAdapter(list[_ExtractedFact])


def parse_facts_response(text: str) -> list[dict[str, Any]]:
	"""Accept only complete JSON fact arrays; never repair model text. 只接受完整 JSON 事实数组，不修补模型文本。"""
	return [item.model_dump() for item in _FACT_RESPONSE.validate_json(text)]


def char_similarity(a: str, b: str) -> float:
	if not a or not b:
		return 0.0
	if len(a) < 2 or len(b) < 2:
		set_a, set_b = set(a), set(b)
	else:
		set_a = {a[i : i + 2] for i in range(len(a) - 1)}
		set_b = {b[i : i + 2] for i in range(len(b) - 1)}
	union = len(set_a | set_b)
	return len(set_a & set_b) / union if union else 0.0


def _normalize_importance(value: Any) -> float:
	if type(value) not in {int, float} or not math.isfinite(value) or not 0 <= value <= 1:
		raise ValueError("Memory importance must be a finite number between 0 and 1")
	return float(value)

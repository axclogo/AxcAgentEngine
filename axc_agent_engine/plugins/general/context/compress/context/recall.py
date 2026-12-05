"""L4 relevance recall. 第四层相关性召回。"""

from __future__ import annotations

import inspect
from typing import Any

from axc_agent_engine.plugins.general.context.compress.context.models import RecallItem
from axc_agent_engine.plugins.general.context.compress.context.scoring import (
	importance_score,
	keyword_score,
	recency_score,
)
from axc_agent_engine.plugins.general.context.compress.host import RecallResource


def local_recall(messages: list[dict[str, Any]], query: str, top_k: int, token_limit: int) -> list[RecallItem]:
	"""Keyword and recency recall over local history. 按关键词和新近程度召回本地历史。"""
	items: list[RecallItem] = []
	total = len(messages)
	for index, message in enumerate(messages):
		if message.get("role") in {"system", "developer"}:
			continue
		text = str(message.get("content", ""))
		score = _combined_score(query, text, message, index, total)
		if score <= 0:
			continue
		items.append(RecallItem(text=text, score=score, message=message))
	selected: list[RecallItem] = []
	used_tokens = 0
	for item in sorted(items, key=lambda item: item.score, reverse=True):
		if len(selected) >= top_k:
			break
		cost = int(item.message.get("token_estimate", max(1, len(item.text) // 4)))
		if used_tokens + cost <= token_limit:
			selected.append(item)
			used_tokens += cost
	return selected


async def read_recall_resource(resource: RecallResource, query: str, top_k: int) -> list[RecallItem]:
	"""Read from sync or async recall resources. 读取同步或异步的召回资源。"""
	result = resource.search(query, top_k=top_k)
	if inspect.isawaitable(result):
		result = await result
	if not isinstance(result, list):
		raise TypeError("Recall search must return a list")
	return [_to_item(item) for item in result]


async def write_recall_resource(resource: RecallResource, texts: list[str], metadata: list[dict[str, Any]]) -> None:
	if not texts:
		return
	result = resource.add_texts(texts, metadata)
	if inspect.isawaitable(result):
		await result


def _combined_score(query: str, text: str, message: dict[str, Any], index: int, total: int) -> float:
	return (
		keyword_score(query, text) * 0.45
		+ recency_score(index, total) * 0.25
		+ importance_score(message) * 0.25
		+ (1.0 if message.get("pinned") else 0.0) * 0.05
	)


def _to_item(raw: Any) -> RecallItem:
	if not isinstance(raw, dict) or not isinstance(raw.get("text"), str):
		raise TypeError("Recall item must be a mapping with string text")
	if type(raw.get("score")) not in {int, float} or not isinstance(raw.get("metadata", {}), dict):
		raise TypeError("Recall item requires numeric score and mapping metadata")
	return RecallItem(text=raw["text"], score=raw["score"], metadata=dict(raw.get("metadata", {})))

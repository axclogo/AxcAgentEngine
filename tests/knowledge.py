"""Deterministic embeddings for contract tests only. 仅用于契约测试的确定性向量。"""


class KeywordEmbedding:
	async def embed(self, texts):
		return [
			[float(token in text.lower()) for token in ("alpha", "python", "vector", "mercury", "venus", "password")]
			+ [1.0]
			for text in texts
		]


class EmptyKnowledgeIndex:
	mode = "WenSuo-BGE"

	async def search_with_trace(self, request):
		from axc_agent_engine.plugins.general.context.knowledge.host import KnowledgeSearchResponse

		return KnowledgeSearchResponse([])


def wensuo_models():
	import os
	from pathlib import Path

	import pytest

	models = os.environ.get("AXC_WENSUO_MODELS_DIR")
	if not models:
		pytest.skip("Set AXC_WENSUO_MODELS_DIR to run real BGE inference")
	return Path(models)

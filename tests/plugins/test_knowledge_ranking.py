"""Preserve backend ranking, thresholds and evidence. 保留后端排名、阈值和证据。"""

import pytest

from axc_agent_engine.extensions import PluginContext
from axc_agent_engine.host import KnowledgePlugin
from axc_agent_engine.plugins.general.context.knowledge.host import (
	KnowledgeSearchResponse,
	RetrievalResult,
	RetrievalTrace,
	WenSuoKnowledgeIndex,
)

pytestmark = pytest.mark.usefixtures("auxiliary_services")


class RankedIndex:
	async def search_with_trace(self, request):
		self.request = request
		return KnowledgeSearchResponse(
			[
				RetrievalResult(
					"exact",
					"Exact identifier",
					0.05,
					"backend",
					citation={"location": {"start": 12}},
					metadata={"truncated": True},
				),
				RetrievalResult("other", "Other passage", 0.9, "backend"),
			],
			trace=RetrievalTrace(request.query, candidate_count=30, returned_count=2),
			ranked=True,
			metadata={"score_kind": "rank_only", "missing_identifiers": ["missing_id"]},
		)


async def test_backend_order_and_threshold_are_not_reinterpreted():
	index = RankedIndex()
	plugin = KnowledgePlugin()
	plugin.initialize({}, PluginContext(resources={"knowledge.index": index}))
	output = await plugin.get_tools()[0].execute({"query": "identifier", "min_score": 0.8, "include_trace": True}, {})
	assert index.request.min_score == 0.8
	assert [hit["id"] for hit in output.content["results"]] == ["exact", "other"]
	assert output.content["trace"]["candidate_count"] == 30
	assert output.content["trace"]["reranked"] is False
	assert '"start": 12' in output.context_view()
	assert "missing_id" in output.context_view()
	assert "rank_only" in output.context_view()
	assert "Text is truncated" in output.context_view()


async def test_mixed_sources_fuse_backend_rank_instead_of_backend_score():
	plugin = KnowledgePlugin()
	plugin.initialize(
		{},
		PluginContext(
			resources={"knowledge.index": RankedIndex(), "knowledge.documents": [{"id": "local", "text": "identifier"}]}
		),
	)
	output = await plugin.get_tools()[0].execute({"query": "identifier", "top_k": 3}, {})
	ids = [hit["id"] for hit in output.content["results"]]
	assert ids.index("exact") < ids.index("other")
	assert output.content["sources"][0]["missing_identifiers"] == ["missing_id"]


async def test_serialized_ranked_response_preserves_empty_status():
	class EmptyIndex:
		async def search(self, request):
			assert request.min_score is None
			return KnowledgeSearchResponse([], ranked=True, metadata={"missing_identifiers": ["absent"]}).to_dict()

	plugin = KnowledgePlugin()
	plugin.initialize({}, PluginContext(resources={"knowledge.index": EmptyIndex()}))
	output = await plugin.get_tools()[0].execute({"query": "absent"}, {})
	assert output.content["results"] == []
	assert "Results: none" in output.context_view()
	assert '"missing_identifiers": ["absent"]' in output.context_view()


async def test_reader_is_optional_and_only_marks_its_own_search_hits():
	class ReadingIndex(RankedIndex):
		async def search_with_trace(self, request):
			response = await super().search_with_trace(request)
			response.results[0].citation.update(document_id="guide.md", doc_sha256="hash", title="Guide")
			response.metadata["sync_status"] = {"incomplete": False, "details": "host-only diagnostic"}
			return response

		async def read_document(self, **args):
			return None

	plain = KnowledgePlugin()
	plain.initialize({}, PluginContext(resources={"knowledge.index": RankedIndex()}))
	assert [item.name for item in plain.get_tools()] == ["knowledge_search"]
	plugin = KnowledgePlugin()
	plugin.initialize(
		{},
		PluginContext(
			resources={
				"knowledge.index": ReadingIndex(),
				"knowledge.documents": [{"id": "local", "text": "identifier"}],
			}
		),
	)
	search, read = plugin.get_tools()
	assert read.name == read.capability == "knowledge_read"
	output = await search.execute({"query": "identifier", "top_k": 3}, {})
	hits = {item["id"]: item for item in output.content["results"]}
	assert hits["exact"]["metadata"]["readable"]
	assert not hits["other"]["metadata"]["readable"]
	assert not hits["local"]["metadata"].get("readable")
	assert "Guide" in output.context_view() and output.context_view().count("Read more with knowledge_read") == 1
	assert output.content["sources"][0]["sync_status"]["details"] == "host-only diagnostic"
	assert "host-only diagnostic" not in output.context_view() and "score=" not in output.context_view()
	missing = await read.execute({"document_id": "gone", "expected_sha256": "hash"}, {})
	assert missing.is_error and "search again" in missing.context_view()
	plugin._mounted_index.read_document = "invalid"
	with pytest.raises(TypeError, match="read_document"):
		plugin.get_tools()


async def test_missing_optional_sdk_fails_without_creating_a_resource(monkeypatch):
	import builtins

	original_import = builtins.__import__
	created = []

	def import_module(name, *args, **kwargs):
		if name == "axc_wensuo":
			raise ModuleNotFoundError("Install axc-agent-engine[knowledge]", name=name)
		return original_import(name, *args, **kwargs)

	monkeypatch.setattr(builtins, "__import__", import_module)
	async with WenSuoKnowledgeIndex(lambda: created.append(True)) as index:
		with pytest.raises(ModuleNotFoundError, match="knowledge"):
			await index.search("guide")
		with pytest.raises(ModuleNotFoundError, match="knowledge"):
			await index.read_document("guide.md", expected_sha256="hash")
	assert not created


def test_host_import_does_not_load_wensuo_or_onnx():
	import subprocess
	import sys

	subprocess.run(
		[
			sys.executable,
			"-c",
			(
				"import sys; from axc_agent_engine.plugins.general.context.knowledge.host import WenSuoKnowledgeIndex; "
				"assert 'axc_wensuo' not in sys.modules; assert 'onnxruntime' not in sys.modules"
			),
		],
		check=True,
	)

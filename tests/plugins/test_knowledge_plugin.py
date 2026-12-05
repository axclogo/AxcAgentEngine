from axc_agent_engine.extensions.resources import ResourceRegistry

"""Validate explicit modes and typed backend contracts. 验证显式模式与类型化后端契约。"""

import pytest

from axc_agent_engine.extensions import PluginContext
from axc_agent_engine.host import KnowledgePlugin
from axc_agent_engine.plugins.general.context.knowledge.host import KnowledgeSearchResponse, RetrievalResult


class Index:
	mode = "WenSuo-BGE"

	async def search_with_trace(self, request):
		self.request = request
		return KnowledgeSearchResponse([RetrievalResult("doc", "content", 0.5, "test")])


@pytest.mark.parametrize("mode", ["WenSuo-BGE", "External-Embedding"])
async def test_explicit_mode_routes_request_to_one_index(mode):
	index = Index()
	index.mode = mode
	plugin = KnowledgePlugin()
	plugin.initialize(
		{"mode": mode, "namespace": "team", "candidate_k": 12},
		PluginContext(resources=ResourceRegistry({"knowledge.index": index})),
	)
	output = await plugin.get_tools()[0].execute({"query": " content ", "include_trace": True}, {})
	assert output.content["mode"] == mode
	assert output.content["results"][0]["id"] == "doc"
	assert index.request.query == "content" and index.request.candidate_k == 12
	assert index.request.filters.namespace == "team" and index.request.include_trace


def test_default_mode_is_wensuo_bge_and_mismatches_fail():
	index = Index()
	plugin = KnowledgePlugin()
	plugin.initialize({}, PluginContext(resources=ResourceRegistry({"knowledge.index": index})))
	with pytest.raises(ValueError, match="must declare mode External-Embedding"):
		plugin.initialize(
			{"mode": "External-Embedding"}, PluginContext(resources=ResourceRegistry({"knowledge.index": index}))
		)
	with pytest.raises(ValueError, match="Unsupported knowledge mode"):
		plugin.initialize({"mode": "WenSuo-BEG"}, PluginContext(resources=ResourceRegistry({"knowledge.index": index})))


@pytest.mark.parametrize("key", ["sources", "chunk_size", "chunk_overlap", "metadata", "rerank", "query_rewrite"])
def test_removed_configuration_is_not_ignored(key):
	with pytest.raises(ValueError, match="Unknown knowledge configuration"):
		KnowledgePlugin().initialize({key: []}, PluginContext(resources=ResourceRegistry({"knowledge.index": Index()})))


@pytest.mark.parametrize(
	"key", ["knowledge.embedding", "knowledge.documents", "knowledge.vector_store", "knowledge.reranker"]
)
def test_removed_mounts_are_not_ignored(key):
	with pytest.raises(ValueError, match="Unsupported knowledge resources"):
		KnowledgePlugin().initialize(
			{}, PluginContext(resources=ResourceRegistry({"knowledge.index": Index(), key: object()}))
		)


async def test_bad_response_and_backend_failure_propagate():
	class BadIndex(Index):
		async def search_with_trace(self, request):
			return {"results": []}

	class FailingIndex(Index):
		async def search_with_trace(self, request):
			raise OSError("backend unavailable")

	for index, error, message in [
		(BadIndex(), TypeError, "KnowledgeSearchResponse"),
		(FailingIndex(), OSError, "unavailable"),
	]:
		plugin = KnowledgePlugin()
		plugin.initialize({}, PluginContext(resources=ResourceRegistry({"knowledge.index": index})))
		with pytest.raises(error, match=message):
			await plugin.get_tools()[0].execute({"query": "content"}, {})


async def test_empty_query_and_invalid_filters_fail():
	plugin = KnowledgePlugin()
	plugin.initialize({}, PluginContext(resources=ResourceRegistry({"knowledge.index": Index()})))
	search = plugin.get_tools()[0]
	assert (await search.execute({"query": "  "}, {})).is_error
	with pytest.raises(TypeError, match="filters must be an object"):
		await search.execute({"query": "content", "filters": []}, {})

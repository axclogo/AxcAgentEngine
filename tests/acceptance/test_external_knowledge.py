"""Keep external retrieval consistent during host updates. 宿主更新期间保持外部检索的一致性。"""

import asyncio

import pytest

from axc_agent_engine.host import AgentModels, KnowledgePlugin, PluginRegistry, ReActPlugin, RunOptions, create_host
from axc_agent_engine.plugins.general.context.knowledge.host import ExternalEmbeddingKnowledgeIndex, KnowledgeDocument
from tests.docs.models import ScriptedModel, tool


class BlockingEmbedding:
	def __init__(self):
		self.entered, self.release = asyncio.Event(), asyncio.Event()
		self.closed = False

	async def embed(self, texts):
		self.entered.set()
		await self.release.wait()
		return [[1.0] for _ in texts]

	async def aclose(self):
		self.closed = True


@pytest.mark.parametrize("mutation", ["delete", "rebuild"])
async def test_host_search_keeps_one_snapshot_during_embedding(tmp_path, mutation):
	embedding = BlockingEmbedding()
	index = ExternalEmbeddingKnowledgeIndex(embedding)
	index.set_documents([KnowledgeDocument("old", "Python original passage")], [[1.0]])
	model = ScriptedModel(
		[
			[tool("knowledge_search", {"query": "Python"})],
			"first",
			[tool("knowledge_search", {"query": "Python"})],
			"second",
		]
	)
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, KnowledgePlugin])
	host = create_host(plugin_registry=registry)
	path = tmp_path / "agent.yaml"
	path.write_text(
		"name: snapshots\nruntime: {allowed_capabilities: [knowledge_read]}\n"
		"plugins: {react: {enabled: true}, knowledge: {enabled: true, mode: External-Embedding}}\n"
	)
	try:
		agent = await host.load_agent_template(path).instantiate(
			models=AgentModels(default=model), mounts={"knowledge.index": index}
		)
		request = asyncio.create_task(agent.run("search", options=RunOptions(stream=False)))
		await asyncio.wait_for(embedding.entered.wait(), 5)
		if mutation == "delete":
			assert await index.delete_documents(["old"]) == 1
		else:
			index.set_documents([KnowledgeDocument("new", "Python replacement passage")], [[1.0]])
		embedding.release.set()
		assert await request == "first"
		first = model.requests[1][0][-1]["content"]
		assert "original passage" in first and "replacement passage" not in first
		assert await agent.run("search again", options=RunOptions(stream=False)) == "second"
		second = model.requests[3][0][-1]["content"]
		assert "original passage" not in second
		assert ("Results: none" if mutation == "delete" else "replacement passage") in second
	finally:
		embedding.release.set()
		await host.close()
	assert not embedding.closed and not model.closed
	assert [doc.id for doc in await index.list_documents()] == ([] if mutation == "delete" else ["new"])


@pytest.mark.parametrize("candidate_k", [0, -1])
async def test_invalid_candidate_count_rejects_activation_then_recovers(tmp_path, candidate_k):
	from axc_agent_engine.host import PluginInitError

	embedding = BlockingEmbedding()
	embedding.release.set()
	index = ExternalEmbeddingKnowledgeIndex(embedding)
	index.set_documents([KnowledgeDocument("doc", "Python guide")], [[1.0]])
	model = ScriptedModel([[tool("knowledge_search", {"query": "Python"})], "found"])
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, KnowledgePlugin])
	host = create_host(plugin_registry=registry)
	path = tmp_path / "invalid.yaml"
	path.write_text(
		"name: candidate-count\nruntime: {allowed_capabilities: [knowledge_read]}\n"
		"plugins: {react: {enabled: true}, knowledge: {enabled: true, mode: External-Embedding}}\n"
	)
	try:
		template = host.load_agent_template(path)
		with pytest.raises(PluginInitError, match="candidate_k must be a positive integer"):
			await template.instantiate(
				models=AgentModels(default=model),
				mounts={"knowledge.index": index},
				overrides={"plugins.knowledge.candidate_k": candidate_k},
			)
		agent = await template.instantiate(models=AgentModels(default=model), mounts={"knowledge.index": index})
		assert await agent.run("search", options=RunOptions(stream=False)) == "found"
		assert "Python guide" in model.requests[-1][0][-1]["content"]
	finally:
		await host.close()
	assert not embedding.closed and not model.closed

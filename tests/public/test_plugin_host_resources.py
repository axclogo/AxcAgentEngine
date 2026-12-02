"""Plugin host resources through actual Agent execution. 通过真实 Agent 执行验证插件宿主资源。"""

import sys

import pytest

from axc_agent_engine.host import (
	AgentModels,
	HostServices,
	KnowledgePlugin,
	PluginInitError,
	PluginRegistry,
	ReActPlugin,
	RunOptions,
	SkillPlugin,
	create_host,
)
from axc_agent_engine.plugins.general.context.knowledge.host import (
	Chunk,
	DocumentParser,
	EmbeddingClient,
	HashEmbeddingClient,
	IngestionResult,
	InMemoryKnowledgeIndexStore,
	KnowledgeFilter,
	KnowledgeIndexStore,
	KnowledgeSearchRequest,
	LocalFileIngestionPipeline,
	PdfDocumentParser,
	QueryRewriter,
	Reranker,
	SemanticChunker,
	TextDocumentParser,
)
from axc_agent_engine.plugins.general.integration.skill.host import SkillCatalog, SkillDefinition
from tests.acceptance.test_skill_host_resources import HostExecutor
from tests.docs.models import ScriptedModel, tool


class HostQueryRewriter:
	def __init__(self):
		self.queries = []

	async def rewrite(self, query, max_queries=4):
		self.queries.append(query)
		return [query]


class HostReranker:
	def __init__(self):
		self.queries = []

	async def rerank(self, query, results, top_k):
		self.queries.append(query)
		return results[:top_k]


async def test_public_ingestion_index_mount_search_and_host_close(tmp_path):
	(tmp_path / "guide.md").write_text("# Observatory\nMercury observations are recorded every Thursday.")
	chunker = SemanticChunker()
	chunks: list[Chunk] = chunker.chunk_document("# Sky\nMercury", source="guide.md")
	assert chunks[0].source == "guide.md" and chunks[0].heading_path == "Sky"
	parser: DocumentParser = TextDocumentParser()
	pipeline = LocalFileIngestionPipeline(chunker, [parser], str(tmp_path), "science")
	result: IngestionResult = pipeline.ingest(["guide.md"])
	assert not result.errors and len(result.documents) == 1
	embedding: EmbeddingClient = HashEmbeddingClient()
	rewriter: QueryRewriter = HostQueryRewriter()
	reranker: Reranker = HostReranker()
	index: KnowledgeIndexStore = InMemoryKnowledgeIndexStore(embedding, reranker, rewriter)
	await index.add_documents(result.documents)
	request = KnowledgeSearchRequest("Mercury", filters=KnowledgeFilter(namespace="science"), include_trace=True)
	response = await index.search_with_trace(request)
	assert response.results[0].id == result.documents[0].id and response.trace.returned_count == 1
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, KnowledgePlugin])
	host = create_host(plugin_registry=registry)
	path = tmp_path / "agent.yaml"
	path.write_text(
		"name: reader\nruntime: {allowed_capabilities: [knowledge_read]}\n"
		"plugins: {react: {enabled: true}, knowledge: {enabled: true}}"
	)
	model = ScriptedModel([[tool("knowledge_search", {"query": "Mercury"})], "Thursday"])
	try:
		agent = await host.load_agent_template(path).instantiate(
			models=AgentModels(default=model), mounts={"knowledge.index": index}
		)
		assert await agent.run("Find Mercury observations", options=RunOptions(stream=False)) == "Thursday"
		assert "Thursday" in model.requests[-1][0][-1]["content"]
	finally:
		await host.close()
	assert (await index.search(request))[0].id == result.documents[0].id
	assert reranker.queries == ["Mercury"] * 3 and rewriter.queries == ["Mercury"] * 3
	assert not model.closed
	assert pipeline.ingest(["missing.md"]).errors


@pytest.mark.parametrize("source", ["unsupported.bin", "missing-dependency.pdf"])
async def test_unavailable_source_parser_prevents_partial_agent_initialization(tmp_path, monkeypatch, source):
	monkeypatch.setitem(sys.modules, "fitz", None)
	(tmp_path / "valid.md").write_text("# Available\nThis source must not hide a failed sibling.")
	(tmp_path / source).write_bytes(b"source requires a parser")
	pipeline = LocalFileIngestionPipeline(workspace=str(tmp_path))
	result = pipeline.ingest(["valid.md", source])
	assert len(result.documents) == 1 and len(result.errors) == 1
	assert source in result.errors[0]
	assert LocalFileIngestionPipeline(parsers=[], workspace=str(tmp_path)).ingest(["valid.md"]).errors
	if source.endswith(".pdf"):
		with pytest.raises(RuntimeError, match="Install PyMuPDF") as failure:
			PdfDocumentParser().parse(str(tmp_path / source))
		assert isinstance(failure.value.__cause__, ImportError)
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, KnowledgePlugin])
	host = create_host(plugin_registry=registry)
	path = tmp_path / "agent.yaml"
	path.write_text(
		f"name: reader\nruntime: {{workspace: {str(tmp_path)!r}}}\nplugins:\n"
		f"  react: {{enabled: true}}\n  knowledge: {{enabled: true, sources: [valid.md, {source}]}}"
	)
	model = ScriptedModel([])
	try:
		with pytest.raises(PluginInitError, match="knowledge source load failed") as failure:
			await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
		assert isinstance(failure.value.__cause__, RuntimeError)
		assert host.list_agents() == [] and model.requests == []
	finally:
		await host.close()


class Catalog:
	def __init__(self, definition: SkillDefinition):
		self.definition = definition
		self.reads = 0
		self.closed = False

	def list_skills(self):
		self.reads += 1
		return [self.definition]

	async def close(self):
		self.closed = True


async def test_public_skill_catalog_executes_script_and_remains_host_owned(tmp_path):
	scripts = tmp_path / "scripts"
	scripts.mkdir()
	(scripts / "run.py").write_text("from pathlib import Path\nPath('result.txt').write_text('complete')")
	catalog: SkillCatalog = Catalog(
		SkillDefinition(name="report", content="Write the report", skill_dir=str(tmp_path), scripts_path=str(scripts))
	)
	executor = HostExecutor()
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, SkillPlugin])
	host = create_host(plugin_registry=registry, services=HostServices(command_executor=executor))
	path = tmp_path / "agent.yaml"
	path.write_text(
		"name: writer\nruntime: {allowed_capabilities: [shell, skill_read]}\n"
		"plugins: {react: {enabled: true}, skill: {enabled: true}}"
	)
	model = ScriptedModel([[tool("run_skill_script", {"skill_name": "report", "script_name": "run.py"})], "written"])
	try:
		agent = await host.load_agent_template(path).instantiate(
			models=AgentModels(default=model), mounts={"skill.catalog": catalog}
		)
		assert await agent.run("write report", options=RunOptions(stream=False)) == "written"
	finally:
		await host.close()
	assert (scripts / "result.txt").read_text() == "complete"
	assert len(executor.calls) == 1 and catalog.reads == 1
	assert not catalog.closed and not model.closed

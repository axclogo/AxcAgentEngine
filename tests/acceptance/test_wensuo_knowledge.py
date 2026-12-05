"""Run real WenSuo through public host APIs. 经公开宿主接口运行真实文索。"""

import asyncio
import threading

import pytest

from axc_agent_engine.host import AgentModels, KnowledgePlugin, PluginRegistry, ReActPlugin, RunOptions, create_host
from axc_agent_engine.plugins.general.context.knowledge.host import KnowledgeSearchRequest, WenSuoKnowledgeIndex
from tests.docs.models import ScriptedModel, tool
from tests.knowledge import wensuo_models

wensuo = pytest.importorskip("axc_wensuo")
from axc_wensuo.config import Config, DenseConfig


async def test_agent_preserves_wensuo_ranking_evidence_failure_and_recovery(tmp_path):
	root = tmp_path / "docs"
	root.mkdir()
	(root / "exact.md").write_text("# 字段\n\nuser_id 说明。\n", encoding="utf-8")
	(root / "other.md").write_text(
		"# 部署安装配置故障排查操作流程\n\n" + "部署安装配置故障排查操作流程。" * 5, encoding="utf-8"
	)
	config = Config(
		root=root,
		name="test",
		index_dir=tmp_path / "index",
		models_dir=wensuo_models(),
		threads=1,
		dense=DenseConfig(enabled=True),
	)
	query = "user_id 部署 安装 配置 故障 排查 操作 流程"
	model = ScriptedModel(
		[
			[tool("knowledge_search", {"query": query, "include_trace": True})],
			"first",
			[tool("knowledge_search", {"query": "user_id"})],
			[tool("knowledge_search", {"query": "变更凭证"})],
			"recovered",
			[tool("knowledge_search", {"query": "变更凭证"})],
			"deleted",
		]
	)
	path = tmp_path / "agent.yaml"
	path.write_text(
		"name: reader\nruntime: {allowed_capabilities: [knowledge_read]}\n"
		"plugins: {react: {enabled: true}, knowledge: {enabled: true}}\n"
	)
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, KnowledgePlugin])
	host = create_host(plugin_registry=registry)
	async with WenSuoKnowledgeIndex(lambda: wensuo.KnowledgeBase(root, config=config)) as index:
		try:
			agent = await host.load_agent_template(path).instantiate(
				models=AgentModels(default=model), mounts={"knowledge.index": index}
			)
			reference = await index.search(query)
			assert reference[0].source == "exact.md" and reference[0].score < reference[1].score
			assert await agent.run(query, options=RunOptions(stream=False)) == "first"
			message = model.requests[-1][0][-1]["content"]
			assert message.index("source=exact.md") < message.index("source=other.md")
			assert reference[0].citation["doc_sha256"] in message and '"kind": "lines"' in message
			(root / "bad.txt").write_bytes(b"\xff\xfe\xff")
			with pytest.raises(wensuo.SyncError) as caught:
				await agent.run("broken source", options=RunOptions(stream=False))
			assert caught.value.issues[0].doc_id == "bad.txt"
			with wensuo.KnowledgeBase(root, config=config) as kb:
				assert kb.sync_status().incomplete
			(root / "bad.txt").unlink()
			(root / "exact.md").write_text("# 变更\n\n变更凭证 Wednesday 已发布。\n", encoding="utf-8")
			assert await agent.run("更新", options=RunOptions(stream=False)) == "recovered"
			assert "Wednesday" in model.requests[-1][0][-1]["content"]
			(root / "exact.md").unlink()
			assert await agent.run("删除", options=RunOptions(stream=False)) == "deleted"
			assert "Wednesday" not in model.requests[-1][0][-1]["content"]
			assert "source=exact.md" not in model.requests[-1][0][-1]["content"]
			assert '"incomplete": false' in model.requests[-1][0][-1]["content"]
		finally:
			await host.close()
		assert await index.search("部署")
	assert not model.closed
	async with WenSuoKnowledgeIndex(lambda: wensuo.KnowledgeBase(root, config=config)) as restarted:
		response = await restarted.search_with_trace(KnowledgeSearchRequest("变更凭证", include_trace=True))
		assert all(hit.source != "exact.md" for hit in response.results)
		assert not response.metadata["sync_status"]["incomplete"]
	with wensuo.KnowledgeBase(root, config=config) as kb:
		assert [doc.doc_id for doc in kb.list_docs().docs] == ["other.md"]
		assert kb.gaps().gaps == []
		assert kb.store.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


@pytest.mark.parametrize("operation", ["search", "read"])
async def test_agent_cancel_then_host_and_resource_shutdown(tmp_path, operation):
	root = tmp_path / "docs"
	root.mkdir()
	(root / "guide.md").write_text("# Guide\n\nuser_id field.")
	config = Config(
		root=root,
		name="cancel",
		index_dir=tmp_path / "index",
		models_dir=wensuo_models(),
		threads=1,
		dense=DenseConfig(enabled=True),
	)
	started, release = threading.Event(), threading.Event()
	closed = []

	class BlockingKB(wensuo.KnowledgeBase):
		def _wait(self):
			started.set()
			assert release.wait(5)

		def search(self, *args, **kwargs):
			self._wait()
			return super().search(*args, **kwargs)

		def read(self, *args, **kwargs):
			self._wait()
			return super().read(*args, **kwargs)

		def close(self):
			super().close()
			closed.append(True)

	with wensuo.KnowledgeBase(root, config=config) as kb:
		hit = kb.search("user_id").results[0]
	args = (
		{"query": "user_id"}
		if operation == "search"
		else {
			"document_id": hit.doc_id,
			"expected_sha256": hit.doc_sha256,
		}
	)
	model = ScriptedModel([[tool(f"knowledge_{operation}", args)], "done"])
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, KnowledgePlugin])
	path = tmp_path / "agent.yaml"
	path.write_text(
		"name: cancel\nruntime: {allowed_capabilities: [knowledge_read]}\n"
		"plugins: {react: {enabled: true}, knowledge: {enabled: true}}\n"
	)
	host = create_host(plugin_registry=registry)
	index = WenSuoKnowledgeIndex(lambda: BlockingKB(root, config=config))
	try:
		agent = await host.load_agent_template(path).instantiate(
			models=AgentModels(default=model), mounts={"knowledge.index": index}
		)
		run = asyncio.create_task(agent.run("read", options=RunOptions(stream=False)))
		assert await asyncio.to_thread(started.wait, 5)
		run.cancel()
		with pytest.raises(asyncio.CancelledError):
			await run
		await host.close()
		assert not closed
	finally:
		release.set()
		await host.close()
		await index.aclose()
	assert closed == [True] and not model.closed
	with wensuo.KnowledgeBase(root, config=config) as kb:
		assert not kb.sync_status().incomplete
		assert kb.search("user_id").results


async def test_wensuo_example_uses_persistent_index_and_citations(tmp_path):
	import hashlib
	from importlib import import_module
	from pathlib import Path
	from shutil import copytree

	module = import_module("examples.03_rag_agent.run")
	example = Path(module.__file__).parent
	copytree(example / "docs", tmp_path / "docs")
	(tmp_path / "wensuo.yaml").write_text((example / "wensuo.yaml").read_text())
	model = ScriptedModel(
		[
			[tool("knowledge_search", {"query": "引擎"})],
			[
				tool(
					"knowledge_read",
					{
						"document_id": "docs/faq.md",
						"expected_sha256": hashlib.sha256((tmp_path / "docs/faq.md").read_bytes()).hexdigest(),
					},
				)
			],
			"cited answer",
		]
	)
	assert await module.main(AgentModels(default=model), tmp_path) == "cited answer"
	message = model.requests[-1][0][-1]["content"]
	assert "AxcAgentEngine" in message and "doc_sha256" in message
	assert not model.closed
	with wensuo.KnowledgeBase(tmp_path) as kb:
		assert kb.sync_status().incomplete is False
		assert kb.list_docs().docs and not kb.gaps().gaps

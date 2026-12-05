"""Accept version-bound reading through Host and Agent. 经宿主与 Agent 验收版本绑定阅读。"""

import hashlib
from contextlib import asynccontextmanager

import pytest

from axc_agent_engine.host import AgentModels, KnowledgePlugin, PluginRegistry, ReActPlugin, RunOptions, create_host
from axc_agent_engine.plugins.general.context.knowledge.host import WenSuoKnowledgeIndex
from tests.docs.models import ScriptedModel, tool
from tests.knowledge import wensuo_models

wensuo = pytest.importorskip("axc_wensuo")
from axc_wensuo.config import Config, DenseConfig


@pytest.fixture
def source(tmp_path):
	root = tmp_path / "docs"
	root.mkdir()
	path = root / "guide.md"
	path.write_text("# Guide\n\n## Fields\n\nuser_id identifies 用户。\n\n## Operations\n\nRestart service.\n")
	config = Config(
		root=root,
		name="reading",
		index_dir=tmp_path / "index",
		models_dir=wensuo_models(),
		threads=1,
		dense=DenseConfig(enabled=True),
	)
	return path, config


def template(host, tmp_path):
	path = tmp_path / "agent.yaml"
	path.write_text(
		"name: reader\nruntime: {allowed_capabilities: [knowledge_read]}\n"
		"plugins: {react: {enabled: true}, knowledge: {enabled: true}}\n"
	)
	return host.load_agent_template(path)


@asynccontextmanager
async def reader_host():
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, KnowledgePlugin])
	host = create_host(plugin_registry=registry)
	try:
		yield host
	finally:
		await host.close()


async def test_search_section_pages_and_reopen_through_public_host(tmp_path, source):
	path, config = source
	args = {
		"document_id": "guide.md",
		"expected_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
		"section": "Guide > Fields",
	}
	model = ScriptedModel(
		[
			[tool("knowledge_search", {"query": "user_id"})],
			[tool("knowledge_read", {**args, "max_chars": 10})],
			[tool("knowledge_read", {**args, "offset": 10})],
			"cited answer",
		]
	)
	async with WenSuoKnowledgeIndex(lambda: wensuo.KnowledgeBase(path.parent, config=config)) as index:
		async with reader_host() as host:
			agent = await template(host, tmp_path).instantiate(
				models=AgentModels(default=model), mounts={"knowledge.index": index}
			)
			assert await agent.run("read the full field definition", options=RunOptions(stream=False)) == "cited answer"
		search = model.requests[1][0][-1]["content"]
		first = model.requests[2][0][-1]["content"]
		last = model.requests[3][0][-1]["content"]
		assert "Read more with knowledge_read" in search and "Guide" in search
		assert args["expected_sha256"] in search and args["expected_sha256"] in first
		assert '"next_offset": 10' in first and '"offset": 10' in last
		assert "Continue with knowledge_read" in first and "End of document or selected section" in last
		assert "用户" in last and "Restart service" not in first + last
		assert await index.read_document(**args)
	assert not model.closed and (config.index_dir / "index.sqlite").exists()
	async with WenSuoKnowledgeIndex(lambda: wensuo.KnowledgeBase(path.parent, config=config)) as reopened:
		assert "user_id" in (await reopened.read_document(**args))["text"]
	with wensuo.KnowledgeBase(path.parent, config=config) as kb:
		assert kb.store.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
		assert not kb.sync_status().incomplete and not kb.gaps().gaps


async def test_changed_read_fails_then_new_search_recovers_and_delete_is_visible(tmp_path, source):
	path, config = source
	old = {"document_id": "guide.md", "expected_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
	updated = "# Guide\n\nuser_id now refers to the external account.\n"
	new = {**old, "expected_sha256": hashlib.sha256(updated.encode()).hexdigest()}
	model = ScriptedModel(
		[
			[tool("knowledge_search", {"query": "user_id"})],
			"searched",
			[tool("knowledge_read", old)],
			[tool("knowledge_search", {"query": "user_id"})],
			[tool("knowledge_read", new)],
			"recovered",
			[tool("knowledge_read", new)],
			"missing",
		]
	)
	async with (
		WenSuoKnowledgeIndex(lambda: wensuo.KnowledgeBase(path.parent, config=config)) as index,
		reader_host() as host,
	):
		agent = await template(host, tmp_path).instantiate(
			models=AgentModels(default=model), mounts={"knowledge.index": index}
		)
		assert await agent.run("search", options=RunOptions(stream=False)) == "searched"
		path.write_text(updated)
		with pytest.raises(wensuo.WenSuoRuntimeError, match="版本已变化"):
			await agent.run("read", options=RunOptions(stream=False))
		assert await agent.run("search again and read", options=RunOptions(stream=False)) == "recovered"
		assert "external account" in model.requests[-1][0][-1]["content"]
		path.unlink()
		assert await agent.run("read removed source", options=RunOptions(stream=False)) == "missing"
		assert "Document or section not found" in model.requests[-1][0][-1]["content"]
	assert not model.closed
	with wensuo.KnowledgeBase(path.parent, config=config) as kb:
		kb.sync(strict=True)
		assert not kb.list_docs().docs and not kb.sync_status().incomplete

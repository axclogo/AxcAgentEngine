"""Opt-in real BGE inference through Host. 显式启用真实 BGE 推理的宿主验收。"""

import hashlib
import os
from pathlib import Path

import pytest

from axc_agent_engine.host import AgentModels, KnowledgePlugin, PluginRegistry, ReActPlugin, RunOptions, create_host
from axc_agent_engine.plugins.general.context.knowledge.host import KnowledgeSearchRequest, WenSuoKnowledgeIndex
from tests.docs.models import ScriptedModel, tool

wensuo = pytest.importorskip("axc_wensuo")
from axc_wensuo.config import Config
from axc_wensuo.embedder_meta import MODEL_FILES, MODEL_NAME


@pytest.fixture
def dense_source(tmp_path):
	models = os.environ.get("AXC_WENSUO_MODELS_DIR")
	if not models:
		pytest.skip("Set AXC_WENSUO_MODELS_DIR to run real BGE inference")
	for name, expected in MODEL_FILES.items():
		assert hashlib.sha256((Path(models) / MODEL_NAME / name).read_bytes()).hexdigest() == expected
	root = tmp_path / "docs"
	root.mkdir()
	text = "# 退款政策\n\n商品购买后七天内可以申请退货，货款退回原支付账户。\n"
	(root / "returns.md").write_text(text)
	(root / "delivery.md").write_text("# 配送规则\n\n订单将在三个工作日内发货。\n")
	config = Config(root=root, name="dense", index_dir=tmp_path / "index", models_dir=Path(models), threads=2)
	return root, config, text


async def test_real_bge_search_read_close_and_reopen(tmp_path, dense_source):
	root, config, text = dense_source
	args = {"document_id": "returns.md", "expected_sha256": hashlib.sha256(text.encode()).hexdigest()}
	model = ScriptedModel(
		[
			[tool("knowledge_search", {"query": "买错东西了能把钱拿回来吗", "include_trace": True})],
			[tool("knowledge_read", args)],
			"verified",
		]
	)
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, KnowledgePlugin])
	path = tmp_path / "agent.yaml"
	path.write_text(
		"name: dense\nruntime: {allowed_capabilities: [knowledge_read]}\n"
		"plugins: {react: {enabled: true}, knowledge: {enabled: true}}\n"
	)
	async with WenSuoKnowledgeIndex(lambda: wensuo.KnowledgeBase(root, config=config)) as index:
		host = create_host(plugin_registry=registry)
		try:
			agent = await host.load_agent_template(path).instantiate(
				models=AgentModels(default=model), mounts={"knowledge.index": index}
			)
			assert await agent.run("核对退款政策", options=RunOptions(stream=False)) == "verified"
			assert "原支付账户" in model.requests[-1][0][-1]["content"]
		finally:
			await host.close()
		response = await index.search_with_trace(KnowledgeSearchRequest("买错东西了能把钱拿回来吗", include_trace=True))
		assert response.metadata["diagnostics"]["dense_candidates"] > 0
		assert any("dense" in hit.metadata["sources"] for hit in response.results)
	assert not model.closed
	async with WenSuoKnowledgeIndex(lambda: wensuo.KnowledgeBase(root, config=config)) as reopened:
		assert (await reopened.read_document(**args))["text"] == text
		assert await reopened.search("退款")

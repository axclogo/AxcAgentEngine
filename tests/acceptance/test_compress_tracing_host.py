"""Mounted compression and tracing contracts through the public host. 通过公开宿主挂载压缩与追踪契约。"""

import pytest

from axc_agent_engine.host import (
	AgentModels,
	CompressPlugin,
	InMemoryKVStore,
	PluginRegistry,
	ReActPlugin,
	TracingPlugin,
	create_host,
)
from axc_agent_engine.plugins.general.context.compress.host import (
	CompressionBoundary,
	CompressionBoundaryStore,
	InMemoryCompressionBoundaryStore,
	KVCompressionBoundaryStore,
	RecallMatch,
	RecallResource,
)
from axc_agent_engine.plugins.general.observability.tracing.host import TraceExporter
from tests.docs.models import ScriptedModel


class Recall:
	def __init__(self):
		self.items: list[RecallMatch] = []
		self.queries = []

	def search(self, query, *, top_k):
		self.queries.append(query)
		return self.items[:top_k]

	async def add_texts(self, texts, metadata):
		self.items.extend({"text": text, "score": 1.0, "metadata": meta} for text, meta in zip(texts, metadata))


@pytest.mark.parametrize("persistent", [False, True])
async def test_mounted_boundary_and_recall_survive_agent_shutdown(tmp_path, persistent):
	kv = InMemoryKVStore()
	boundary: CompressionBoundaryStore = (
		KVCompressionBoundaryStore(kv) if persistent else InMemoryCompressionBoundaryStore()
	)
	recall: RecallResource = Recall()
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, CompressPlugin])
	host = create_host(plugin_registry=registry)
	path = tmp_path / "agent.yaml"
	path.write_text(
		"name: worker\nplugins:\n  react: {enabled: true}\n  compress:\n    enabled: true\n    boundary: {resource: bounds}\n    recall: {resource: recall}\n    summary: {after_rounds: 10}\n"
	)
	model = ScriptedModel(["first", "second"])
	try:
		agent = await host.load_agent_template(path).instantiate(
			models=AgentModels(default=model, utility=ScriptedModel(["summary"])),
			mounts={"bounds": boundary, "recall": recall},
		)
		assert await agent.run("remember delivery", session_id="s") == "first"
		assert await agent.run("delivery status", session_id="s") == "second"
		assert "first" in str(model.requests[-1][0])
		state = await agent.compact_session("s")
		assert state.summary == "summary"
	finally:
		await host.close()
	record: CompressionBoundary = await boundary.load("worker", "s")
	assert record.summary == "summary" and record.round_count == 2
	assert recall.queries == ["remember delivery", "delivery status"] and len(recall.items) == 4
	assert CompressionBoundary.from_dict(record.to_dict()) == record
	await boundary.delete("worker", "s")
	assert await boundary.load("worker", "s") is None
	await boundary.save(record)
	await boundary.clear("worker")
	assert await boundary.load("worker", "s") is None


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_exporter_receives_real_spans_and_async_work_drains_on_close(tmp_path, asynchronous):
	received = []

	async def export_async(span):
		received.append(span)

	def export_sync(span):
		received.append(span)

	exporter: TraceExporter = export_async if asynchronous else export_sync
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, TracingPlugin])
	host = create_host(plugin_registry=registry)
	path = tmp_path / "trace.yaml"
	path.write_text("name: traced\nplugins:\n  react: {enabled: true}\n  tracing: {enabled: true, output: store}\n")
	try:
		agent = await host.load_agent_template(path).instantiate(
			models=AgentModels(default=ScriptedModel(["done"])), mounts={"tracing.exporter": exporter}
		)
		assert await agent.run("run", session_id="s") == "done"
	finally:
		await host.close()
	assert {span["type"] for span in received} >= {"execution", "llm_call"}
	assert all(span["agent_name"] == "traced" for span in received)

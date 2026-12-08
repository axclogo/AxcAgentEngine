from unittest.mock import AsyncMock

import pytest

pytestmark = pytest.mark.usefixtures("auxiliary_services")

from axc_agent_engine.extensions import PluginContext
from axc_agent_engine.extensions.execution import ExecutionConfig, ExecutionContext
from axc_agent_engine.extensions.host import HostServices
from axc_agent_engine.extensions.resources import ResourceRegistry
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.general.context.compress.context.boundary import (
	CompressionBoundary,
	InMemoryCompressionBoundaryStore,
	KVCompressionBoundaryStore,
)
from axc_agent_engine.plugins.general.context.compress.plugin import CompressPlugin
from tests.host import host_engine
from tests.models import TextProvider, scripted_text_model


@pytest.mark.asyncio
async def test_compress_plugin_persists_and_restores_boundary():
	store = InMemoryCompressionBoundaryStore()
	ctx = PluginContext(
		resources=ResourceRegistry({"boundary": store}), utility_model=TextProvider(AsyncMock(return_value="summary"))
	)
	plugin = CompressPlugin()
	plugin.initialize(
		{
			"summary": {"after_rounds": 1},
			"boundary": {"resource": "boundary"},
		},
		ctx,
	)
	exec_ctx = ExecutionContext(config=ExecutionConfig())
	exec_ctx.state.metadata["agent_name"] = "agent"
	exec_ctx.state.metadata["session_id"] = "s1"
	await plugin.on_execution_start(exec_ctx)
	await plugin.on_round_end(exec_ctx, "hello", "world", [])
	boundary = await store.load("agent", "s1")
	assert boundary is not None
	assert boundary.round_count == 1

	restored = CompressPlugin()
	restored.initialize({"boundary": {"resource": "boundary"}}, ctx)
	exec_ctx = ExecutionContext(state=exec_ctx.state)
	await restored.on_execution_start(exec_ctx)
	assert restored._run(exec_ctx)._round_count == 1


@pytest.mark.asyncio
async def test_compress_plugin_restores_file_cache_after_summary():
	@scripted_text_model
	class LLM:
		async def ask(self, prompt):
			return "summary"

	store = InMemoryCompressionBoundaryStore()
	ctx = PluginContext(utility_model=LLM(), resources=ResourceRegistry({"boundary": store}))
	plugin = CompressPlugin()
	plugin.initialize(
		{
			"summary": {"after_rounds": 1},
			"boundary": {"resource": "boundary"},
		},
		ctx,
	)
	exec_ctx = ExecutionContext(config=ExecutionConfig())
	exec_ctx.state.metadata["agent_name"] = "agent"
	exec_ctx.state.metadata["session_id"] = "s1"

	await plugin.on_execution_start(exec_ctx)
	await plugin.post_tool_call(
		exec_ctx,
		"file_read",
		{"path": "src/app.py"},
		ToolOutput.json_output(
			{
				"path": "src/app.py",
				"text": "print('cached')",
				"start_line": 1,
				"end_line": 1,
				"total_lines": 1,
			}
		),
		8,
	)
	await plugin.on_round_end(exec_ctx, "read file", "done", [])

	restored = CompressPlugin()
	restored.initialize({"boundary": {"resource": "boundary"}}, ctx)
	exec_ctx = ExecutionContext(state=exec_ctx.state)
	await restored.on_execution_start(exec_ctx)
	messages = await restored.transform_messages([{"role": "user", "content": "continue"}], exec_ctx)
	assert any("[恢复的文件缓存]" in m.get("content", "") for m in messages)
	assert any("print('cached')" in m.get("content", "") for m in messages)


@pytest.mark.asyncio
async def test_compress_plugin_generates_and_persists_tool_summary():
	@scripted_text_model
	class LLM:
		async def ask(self, prompt):
			assert "file_read" in prompt
			return "Read src/app.py and found cached content."

	store = InMemoryCompressionBoundaryStore()
	ctx = PluginContext(utility_model=LLM(), resources=ResourceRegistry({"boundary": store}))
	plugin = CompressPlugin()
	plugin.initialize(
		{
			"tool_summary": {"enabled": True},
			"boundary": {"resource": "boundary"},
		},
		ctx,
	)
	exec_ctx = ExecutionContext(config=ExecutionConfig())
	exec_ctx.state.metadata["agent_name"] = "agent"
	exec_ctx.state.metadata["session_id"] = "s1"

	await plugin.on_execution_start(exec_ctx)
	await plugin.post_tool_call(exec_ctx, "file_read", {"path": "src/app.py"}, ToolOutput.text("cached content"), 12)
	await plugin.on_round_end(exec_ctx, "read", "done", [{"name": "file_read"}])

	boundary = await store.load("agent", "s1")
	assert boundary is not None
	assert boundary.tool_summaries == ["Read src/app.py and found cached content."]

	restored = CompressPlugin()
	restored.initialize({"boundary": {"resource": "boundary"}}, ctx)
	exec_ctx = ExecutionContext(state=exec_ctx.state)
	await restored.on_execution_start(exec_ctx)
	messages = await restored.transform_messages([{"role": "user", "content": "continue"}], exec_ctx)
	assert any("[工具摘要]" in m.get("content", "") for m in messages)


@pytest.mark.asyncio
async def test_boundary_roundtrip_and_store_clones():
	boundary = CompressionBoundary.from_dict(
		{
			"agent_name": "a",
			"session_id": "s",
			"summary": "",
			"round_count": 2,
			"rounds_covered": 1,
			"last_message_index": 9,
			"buffer": ["x", ""],
			"file_cache": [{"path": "p"}],
			"tool_summaries": ["t", ""],
			"durable_results": ["d", ""],
			"updated_at": 3.5,
		}
	)
	assert boundary.round_count == 2
	assert boundary.file_cache == [{"path": "p"}]
	assert boundary.tool_summaries == ["t", ""]

	store = InMemoryCompressionBoundaryStore()
	await store.save(boundary)
	loaded = await store.load("a", "s")
	loaded.buffer.append("mutated")
	assert (await store.load("a", "s")).buffer == ["x", ""]
	await store.delete("a", "s")
	assert await store.load("a", "s") is None


@pytest.mark.asyncio
async def test_kv_boundary_store_requires_resources_and_uses_one_key_format():
	class KV:
		def __init__(self):
			self.data = {}
			self.deleted = []

		async def find_value(self, key):
			return self.data.get(key)

		async def set_value(self, key, value):
			self.data[key] = value

		async def delete_value(self, key):
			self.deleted.append(key)
			self.data.pop(key, None)

	with pytest.raises(ValueError, match="KV store"):
		KVCompressionBoundaryStore(None)
	store = KVCompressionBoundaryStore(KV(), prefix="p:")
	with pytest.raises(ValueError, match="session ID"):
		await store.load("a", "")
	with pytest.raises(ValueError, match="session ID"):
		await store.save(CompressionBoundary(agent_name="a", session_id=""))
	assert store.kv_store.data == {}
	await store.save(CompressionBoundary(agent_name="a", session_id="s", summary="sum"))
	assert await store.load("a", "s")
	await store.delete("a", "s")
	assert store.kv_store.deleted == ["v2:p:a:s"]
	old = CompressionBoundary(agent_name="a:b", session_id="中", summary="private")
	store.kv_store.data["p:a:b:中"] = old.to_dict()
	assert await store.load("a:b", "中") is None
	await store.save(old)
	assert (await store.load("a:b", "中")).summary == "private"
	assert await store.load("a", "b:中") is None
	await store.save(CompressionBoundary(agent_name="a", session_id="b:中", summary="second"))
	await store.delete("a", "b:中")
	assert (await store.load("a:b", "中")).summary == "private"
	await store.delete("a:b", "中")
	assert await store.load("a:b", "中") is None


async def test_kv_clear_removes_encoded_records_only_for_agent():
	from axc_agent_engine.adapters.storage.in_memory import InMemoryKVStore

	kv = InMemoryKVStore()
	store = KVCompressionBoundaryStore(kv)
	for name in ("team", "team:one", "team:one:two"):
		for sid in ("plain", "old:session"):
			boundary = CompressionBoundary(agent_name=name, session_id=sid, summary=name)
			await store.save(boundary)
	await store.clear("team:one")
	assert await store.load("team:one", "plain") is None
	assert await store.load("team:one", "old:session") is None
	for name in ("team", "team:one:two"):
		assert (await store.load(name, "old:session")).summary == name


async def test_reset_excludes_stale_summary_from_next_model_input(tmp_path):
	import asyncio

	import yaml

	from axc_agent_engine.adapters.storage.in_memory import InMemoryKVStore
	from axc_agent_engine.bundles.builtin import ReActPlugin
	from axc_agent_engine.extensions.models import AgentModels
	from axc_agent_engine.extensions.schema import LLMMessage, LLMResponse
	from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
	from tests.models import TextProvider

	class Model:
		model = "offline"
		tool_name_mapping = None

		def __init__(self):
			self.requests = []
			self.entered, self.release = asyncio.Event(), asyncio.Event()
			self.release.set()

		async def chat(self, messages, tools=None, **kwargs):
			self.requests.append(str(messages))
			self.entered.set()
			await self.release.wait()
			return LLMResponse(message=LLMMessage(content="reply"))

		async def ask(self, prompt, **kwargs):
			return "summary-private" if "private" in prompt else "fresh-summary"

	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, CompressPlugin])
	engine = host_engine(plugin_registry=registry, services=HostServices(kv_store=InMemoryKVStore()))
	model = Model()

	async def agent(name, concurrent):
		path = tmp_path / f"{name}.yaml"
		path.write_text(
			yaml.safe_dump(
				{
					"name": name,
					"runtime": {"concurrency": {"max_session_concurrent_runs": concurrent}},
					"plugins": {
						"react": {"enabled": True},
						"compress": {"enabled": True, "summary": {"after_rounds": 1}},
					},
				}
			)
		)
		return await engine.load_agent_template(str(path)).instantiate(
			models=AgentModels(default=model, utility=TextProvider(model.ask))
		)

	try:
		alpha, beta = await agent("alpha", 0), await agent("beta", 1)
		for target, sid in [(alpha, "a"), (alpha, "b"), (beta, "a")]:
			await target.run("private", session_id=sid)
		alpha.name = beta.name
		await alpha.reset_session("a")
		await alpha.run("continue", session_id="a")
		assert "private" not in model.requests[-1]
		await alpha.run("continue", session_id="b")
		assert "summary-private" in model.requests[-1]

		model.entered.clear()
		model.release.clear()
		task = asyncio.create_task(alpha.run("private", session_id="b"))
		await asyncio.wait_for(model.entered.wait(), 2)
		with pytest.raises(RuntimeError, match="active"):
			await alpha.reset_session("b")
		with pytest.raises(RuntimeError, match="active"):
			await alpha.clear_sessions()
		await alpha.reset_session("a")
		model.release.set()
		await asyncio.wait_for(task, 2)
		await alpha.clear_sessions()
		for sid in ("a", "b"):
			await alpha.run("continue", session_id=sid)
			assert "private" not in model.requests[-1]
		await beta.run("continue", session_id="a")
		assert "summary-private" in model.requests[-1]
	finally:
		model.release.set()
		await engine.close()


async def test_in_memory_boundary_clear_leaves_other_agents():
	store = InMemoryCompressionBoundaryStore()
	for name in ("alpha", "beta"):
		for sid in ("a", "b"):
			await store.save(CompressionBoundary(agent_name=name, session_id=sid, summary=name))
	await store.clear("alpha")
	for sid in ("a", "b"):
		assert await store.load("alpha", sid) is None
		assert (await store.load("beta", sid)).summary == "beta"


@pytest.mark.parametrize("mounted", [False, True])
def test_named_boundary_store_fails_if_missing_or_incomplete(mounted):
	from axc_agent_engine.adapters.storage.in_memory import InMemoryKVStore
	from axc_agent_engine.extensions.resources import ResourceNotFoundError, ResourceTypeError

	ctx = PluginContext(kv_store=InMemoryKVStore(), resources=ResourceRegistry({"named": object()} if mounted else {}))
	with pytest.raises(ResourceTypeError if mounted else ResourceNotFoundError):
		CompressPlugin().initialize({"boundary": {"resource": "named"}}, ctx)


@pytest.mark.parametrize(
	("key", "value"),
	[
		("buffer", "one,two"),
		("durable_results", [1]),
		("tool_summaries", None),
		("file_cache", [{"path": "ok"}, "bad"]),
		("summary", None),
		("round_count", "2"),
		("round_count", True),
		("updated_at", "3.5"),
	],
)
async def test_corrupt_stored_boundary_stops_restore(key, value):
	from axc_agent_engine.adapters.storage.in_memory import InMemoryKVStore

	kv = InMemoryKVStore()
	await kv.set_value("v2:compress:boundary:a:s", {"agent_name": "a", "session_id": "s", key: value})
	with pytest.raises(ValueError, match=key):
		await KVCompressionBoundaryStore(kv).load("a", "s")

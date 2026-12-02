"""Trace persistence uses injected stores even while empty. 追踪持久化使用尚为空的宿主存储。"""

from axc_agent_engine.host import (
	AgentModels,
	HostServices,
	InMemoryKVStore,
	InMemorySpanStore,
	LLMMessage,
	LLMResponse,
	PluginRegistry,
	ReActPlugin,
	TracingPlugin,
	create_host,
)
from tests.engine.test_public_agent_api import LookupPlugin, PublicModel


class EmptySpanStore(InMemorySpanStore):
	def __len__(self):
		return len(self._spans)


class EmptyKVStore(InMemoryKVStore):
	def __len__(self):
		return len(self._data)


class LookupModel(PublicModel):
	async def chat(self, messages, tools=None, **kwargs):
		if any(message.get("role") == "tool" for message in messages):
			return await super().chat(messages, tools, **kwargs)
		return LLMResponse(
			LLMMessage(
				tool_calls=[{"id": "lookup-1", "type": "function", "function": {"name": "lookup", "arguments": "{}"}}]
			)
		)


async def test_empty_host_trace_stores_receive_and_retain_records_after_close(tmp_path):
	spans, kv = EmptySpanStore(), EmptyKVStore()
	assert not spans and not kv
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, TracingPlugin, LookupPlugin])
	host = create_host(plugin_registry=registry, services=HostServices(span_store=spans, kv_store=kv))
	path = tmp_path / "worker.yaml"
	path.write_text(
		"name: worker\nplugins:\n  react: {enabled: true}\n  lookup: {enabled: true}\n"
		"  tracing: {enabled: true, output: store, audit_mode: true}\n"
	)
	try:
		agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=LookupModel()))
		assert await agent.run("look up", session_id="trace-session") == "answer"
	finally:
		await host.close()
	records = await spans.query_by_session("trace-session")
	assert {record["type"] for record in records} >= {"execution", "llm_call", "tool_call"}
	assert all(record["agent_name"] == "worker" for record in records)
	audit_keys = await kv.list_keys("audit:")
	assert len(audit_keys) == 1
	assert (await kv.get_value(audit_keys[0]))["tool_name"] == "lookup"

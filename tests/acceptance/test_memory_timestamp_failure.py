"""Reject corrupted timestamps through public Host runs. 经公开宿主运行拒绝损坏的时间戳。"""

import pytest

from axc_agent_engine.host import (
	AgentModels,
	HostServices,
	InMemoryKVStore,
	MemoryPlugin,
	PluginRegistry,
	ReActPlugin,
	create_host,
)
from tests.docs.models import ScriptedModel


@pytest.mark.parametrize(
	"field,access", [("created_at", ""), ("created_at", "2026-12-04T00:00:00+00:00"), ("last_accessed_at", "")]
)
async def test_bad_timestamp_fails_and_corrected_store_recovers(tmp_path, field, access):
	store = InMemoryKVStore()
	key = "memory:default:remember"
	record = {
		"id": "remember",
		"layer": "episodic",
		"content": "Persisted operator preference",
		"created_at": "2026-12-04T00:00:00+00:00",
		"last_accessed_at": access,
		"metadata": {},
	}
	record[field] = "invalid timestamp"
	await store.set_value(key, record)
	path = tmp_path / "agent.yaml"
	path.write_text(
		"name: reader\nplugins:\n  react: {enabled: true}\n  memory: {enabled: true, auto_extract: false, scope_keys: [], ttl_days: 7}\n"
	)
	registry = PluginRegistry()
	registry.register_plugins((ReActPlugin, MemoryPlugin))
	for broken in (True, False):
		model = ScriptedModel(["done"])
		host = create_host(plugin_registry=registry, services=HostServices(kv_store=store))
		try:
			agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
			if broken:
				with pytest.raises((ValueError, ExceptionGroup)) as failure:
					await agent.run("hello")
				if isinstance(failure.value, ExceptionGroup):
					matched, remaining = failure.value.split(ValueError)
					assert matched is not None and remaining is None
				else:
					assert "Invalid isoformat" in str(failure.value)
				assert (await store.get_value(key))[field] == "invalid timestamp"
			else:
				assert await agent.run("hello") == "done"
		finally:
			await host.close()
		assert not model.closed
		record[field] = "2026-12-04T00:00:00+00:00"
		await store.set_value(key, record)

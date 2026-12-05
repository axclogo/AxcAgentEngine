"""External graph results remain readable without re-inlining them. 外置图结果可完整读取，不再重复内联。"""

import json

from axc_agent_engine.host import (
	AgentModels,
	GraphPlugin,
	HostServices,
	InMemoryArtifactStore,
	PluginRegistry,
	ReActPlugin,
	create_host,
)
from axc_agent_engine.plugins.general.context.graph.host import InMemoryGraphStore
from tests.docs.models import ScriptedModel, tool


async def test_host_graph_externalization_keeps_payload_in_artifact(tmp_path):
	graph, artifacts = InMemoryGraphStore(), InMemoryArtifactStore()
	graph.upsert_entity("evidence", description="X" * 3000)
	registry = PluginRegistry()
	registry.register_plugins((ReActPlugin, GraphPlugin))
	path = tmp_path / "agent.yaml"
	path.write_text("""name: graph-externalization
runtime: {allowed_capabilities: [graph_read]}
plugins:
  react: {enabled: true}
  graph: {enabled: true, max_result_bytes: 64}
""")
	model = ScriptedModel([[tool("graph_search", {"query": "evidence"})], "done"])
	host = create_host(plugin_registry=registry, services=HostServices(artifact_store=artifacts))
	try:
		agent = await host.load_agent_template(path).instantiate(
			models=AgentModels(default=model),
			mounts={"graph.store": graph},
		)
		assert await agent.run("lookup") == "done"
		message = next(item["content"] for item in model.requests[-1][0] if item.get("role") == "tool")
		assert "X" * 3000 not in message
		assert "artifact_read" in message and "artifact_page" in message
		identifier = message.split("artifact_id=", 1)[1].split("，", 1)[0]
		payload = json.loads((await artifacts.read_artifact(identifier, limit=10000)).content)
		assert payload["results"][0]["entity"]["description"] == "X" * 3000
	finally:
		await host.close()
	assert graph.entity_count() == 1
	assert (await artifacts.read_artifact(identifier, limit=10000)).content

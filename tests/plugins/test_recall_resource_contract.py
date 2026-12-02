"""Recall configuration is explicit and cannot silently change sources. 召回配置显式生效，不静默切换来源。"""

import pytest

from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.resources import ResourceNotFoundError, ResourceRegistry
from axc_agent_engine.plugins.general.context.compress.plugin import CompressPlugin


class RecallResource:
	def __init__(self):
		self.writes = []
		self.queries = []

	def search(self, query, top_k):
		self.queries.append(query)
		return []

	async def add_texts(self, texts, metadata):
		self.writes.append(texts)


@pytest.mark.parametrize("resource", [None, object()])
def test_missing_or_incomplete_named_recall_fails_at_initialization(resource):
	resources = ResourceRegistry({"recall": resource}) if resource is not None else ResourceRegistry()
	with pytest.raises(ResourceNotFoundError if resource is None else TypeError):
		CompressPlugin().initialize({"recall": {"resource": "recall"}}, PluginContext(resources=resources))


async def test_disabled_recall_does_not_read_or_write_external_resource():
	resource = RecallResource()
	plugin = CompressPlugin()
	plugin.initialize(
		{"recall": {"enabled": False, "resource": "recall"}},
		PluginContext(resources=ResourceRegistry({"recall": resource})),
	)
	ctx = ExecutionContext()
	(await plugin.transform_messages([{"role": "user", "content": "hello"}], ctx, "hello"))
	await plugin.on_round_end(ctx, "hello", "answer", [])
	assert resource.writes == [] and resource.queries == []


async def test_empty_external_recall_does_not_switch_to_local_history():
	resource = RecallResource()
	plugin = CompressPlugin()
	plugin.initialize(
		{"recall": {"resource": "recall"}}, PluginContext(resources=ResourceRegistry({"recall": resource}))
	)
	ctx = ExecutionContext()
	messages = await plugin.transform_messages([{"role": "user", "content": "hello"}], ctx, "hello")
	assert resource.queries == ["hello"]
	assert not any("[召回上下文]" in message["content"] for message in messages)


async def test_async_recall_stays_on_its_host_loop_and_remains_cancellable():
	import asyncio

	loop = asyncio.get_running_loop()
	entered = asyncio.Event()

	class Resource(RecallResource):
		async def search(self, query, top_k):
			assert asyncio.get_running_loop() is loop
			entered.set()
			await asyncio.Event().wait()

	plugin = CompressPlugin()
	plugin.initialize(
		{"recall": {"resource": "recall"}}, PluginContext(resources=ResourceRegistry({"recall": Resource()}))
	)
	operation = asyncio.create_task(
		plugin.transform_messages([{"role": "user", "content": "hello"}], ExecutionContext(), "hello")
	)
	await asyncio.wait_for(entered.wait(), 1)
	operation.cancel()
	with pytest.raises(asyncio.CancelledError):
		await operation

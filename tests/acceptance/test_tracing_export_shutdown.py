"""Public Host shutdown owns every outstanding span export. 公开宿主关闭回收全部未完成跨度导出。"""

import asyncio

import pytest

from axc_agent_engine.host import (
	AgentModels,
	ExecutionTimeoutError,
	PluginRegistry,
	ReActPlugin,
	TracingPlugin,
	create_host,
)
from axc_agent_engine.plugins.general.observability.tracing.host import TraceExporter
from tests.acceptance.test_behavior_close_timeouts import leaves
from tests.docs.models import ScriptedModel


async def trace_host(tmp_path, exporter: TraceExporter):
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, TracingPlugin])
	host = create_host(plugin_registry=registry)
	config = tmp_path / "agent.yaml"
	config.write_text("name: traces\nplugins:\n  react: {enabled: true}\n  tracing: {enabled: true, output: store}\n")
	agent = await host.load_agent_template(config).instantiate(
		models=AgentModels(default=ScriptedModel(["delivered"])), mounts={"tracing.exporter": exporter}
	)
	assert await agent.run("deliver") == "delivered"
	return host


@pytest.mark.parametrize("second_failure", [False, True])
async def test_export_failure_does_not_abandon_siblings_or_replay_errors(tmp_path, second_failure):
	fail, release = asyncio.Event(), asyncio.Event()
	original, sibling = ConnectionError("LLM export failed"), OSError("round export failed")
	ledger = tmp_path / "exported.txt"

	async def exporter(span):
		await (fail if span["type"] == "llm_call" else release).wait()
		with ledger.open("a") as output:
			output.write(span["type"] + "\n")
		if span["type"] == "llm_call":
			raise original
		if second_failure and span["type"] == "round_end":
			raise sibling

	host = await trace_host(tmp_path, exporter)
	close = asyncio.create_task(host.close())
	try:
		assert not (await asyncio.wait({close}, timeout=0.03))[0]
		fail.set()
		assert not (await asyncio.wait({close}, timeout=0.03))[0]
		assert ledger.read_text().splitlines() == ["llm_call"]
	finally:
		fail.set()
		release.set()
		with pytest.raises(ExceptionGroup) as error:
			await close
		await host.close()
	assert leaves(error.value) == ([original, sibling] if second_failure else [original])
	assert sorted(ledger.read_text().splitlines()) == ["execution", "llm_call", "round_end"]


async def test_cancelled_host_close_waiter_keeps_export_ownership_until_retry(tmp_path):
	release = asyncio.Event()
	ledger = tmp_path / "exported.txt"

	async def exporter(span):
		await release.wait()
		with ledger.open("a") as output:
			output.write(span["type"] + "\n")

	host = await trace_host(tmp_path, exporter)
	first = asyncio.create_task(host.close())
	assert not (await asyncio.wait({first}, timeout=0.03))[0]
	first.cancel()
	with pytest.raises(asyncio.CancelledError):
		await first
	retry = asyncio.create_task(host.close())
	try:
		assert not (await asyncio.wait({retry}, timeout=0.03))[0]
		assert not ledger.exists()
	finally:
		release.set()
		await retry
	assert sorted(ledger.read_text().splitlines()) == ["execution", "llm_call", "round_end"]
	await host.close()


@pytest.mark.parametrize("failed_export", [False, True])
async def test_close_deadline_keeps_pending_exports_for_host_retry(tmp_path, failed_export):
	release = asyncio.Event()
	ledger = tmp_path / "exported.txt"
	original = ConnectionError("first export failed before shutdown")

	async def exporter(span):
		failed = failed_export and span["type"] == "llm_call"
		if not failed:
			await release.wait()
		with ledger.open("a") as output:
			output.write(span["type"] + "\n")
		if failed:
			raise original

	host = await trace_host(tmp_path, exporter)
	try:
		with pytest.raises(ExceptionGroup) as error:
			await host.close()
		if failed_export:
			assert leaves(error.value) == [original]
			assert isinstance(original.__context__, (asyncio.CancelledError, TimeoutError))
			assert ledger.read_text().splitlines() == ["llm_call"]
		else:
			assert any(isinstance(item, ExecutionTimeoutError) for item in leaves(error.value))
			assert not ledger.exists()
		retry = asyncio.create_task(host.close())
		assert not (await asyncio.wait({retry}, timeout=0.03))[0]
	finally:
		release.set()
		await host.close()
	await retry
	assert sorted(ledger.read_text().splitlines()) == ["execution", "llm_call", "round_end"]


async def test_provider_cancelled_export_is_not_successful_shutdown(tmp_path):
	original = asyncio.CancelledError("provider cancelled its export")
	ledger = tmp_path / "exported.txt"

	async def exporter(span):
		if span["type"] == "llm_call":
			raise original
		with ledger.open("a") as output:
			output.write(span["type"] + "\n")

	host = await trace_host(tmp_path, exporter)
	try:
		with pytest.raises(BaseExceptionGroup) as error:
			await host.close()
		assert leaves(error.value) == [original]
	finally:
		await host.close()
	assert sorted(ledger.read_text().splitlines()) == ["execution", "round_end"]

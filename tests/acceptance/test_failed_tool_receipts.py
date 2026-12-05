"""Failed tools retain committed evidence across restart. 失败工具在重启后仍保留已确认的回执。"""

import pytest

from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.host import (
	AgentModels,
	HostActionRequiredError,
	HostServices,
	InMemoryCheckpointStore,
	PluginRegistry,
	ProviderError,
	ReActPlugin,
	RunOptions,
	create_host,
)
from tests.acceptance.test_execution_modes import answer
from tests.acceptance.test_task_delivery import DeliveryModel, tool
from tests.acceptance.test_tool_argument_types import AmountWriter


class PartialWriter(AmountWriter):
	async def write(self, arguments, context):
		await super().write(arguments, context)
		return ToolOutput(
			content="Post-write validation failed",
			is_error=True,
			context_records={"write:amount": {"amount": arguments["amount"], "written": True}},
		)


def compose_writer(root, store):
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, PartialWriter])
	path = root / "agent.yaml"
	path.write_text("name: writer\nplugins: {react: {enabled: true}, amount_writer: {enabled: true}}")
	host = create_host(
		plugin_registry=registry,
		services=HostServices(checkpoint_store=store),
		resources={"output": root / "amounts.txt", "parameter_type": "number"},
	)
	return host, host.load_agent_template(path)


async def test_failed_output_receipts_survive_public_host_restart(tmp_path):
	def stop_after_round(messages):
		raise RuntimeError("interrupt after committed round")

	store = InMemoryCheckpointStore()
	host, template = compose_writer(tmp_path, store)
	try:
		model = DeliveryModel([tool("write_amount", {"amount": 7}), stop_after_round])
		agent = await template.instantiate(models=AgentModels(default=model))
		with pytest.raises(ProviderError, match="interrupt after committed round"):
			await agent.run("write", options=RunOptions(run_id="partial"))
		assert (tmp_path / "amounts.txt").read_text() == "7\n"
		checkpoint = await store.find_latest_checkpoint("partial")
		messages = checkpoint.state["messages"]
		receipt = next(message for message in messages if message.get("role") == "tool")
		assert receipt["context_records"] == {"write:amount": {"amount": 7, "written": True}}
	finally:
		await host.close()

	def resumed(messages):
		assert any('"written":true' in message.get("content", "") for message in messages)
		return answer("acknowledged partial write")

	host, template = compose_writer(tmp_path, store)
	try:
		agent = await template.instantiate(models=AgentModels(default=DeliveryModel([resumed])))
		assert await agent.resume_run("partial") == "acknowledged partial write"
		assert (tmp_path / "amounts.txt").read_text() == "7\n"
	finally:
		await host.close()


async def test_rejected_sensitive_receipt_cannot_resume_or_repeat_confirmed_write(tmp_path):
	from axc_agent_engine.host import SafetyPlugin

	class SensitiveWriter(AmountWriter):
		async def write(self, arguments, context):
			await super().write(arguments, context)
			return ToolOutput(content="written", context_records={"write": {"contact": "13912345678"}})

	store = InMemoryCheckpointStore()
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, SensitiveWriter, SafetyPlugin])
	path = tmp_path / "agent.yaml"
	path.write_text(
		"name: writer\nplugins: {react: {enabled: true}, amount_writer: {enabled: true}, safety: {enabled: true, pii_masking: true}}"
	)
	for restore in (False, True):
		host = create_host(
			plugin_registry=registry,
			services=HostServices(checkpoint_store=store),
			resources={"output": tmp_path / "amounts.txt", "parameter_type": "number"},
		)
		model = DeliveryModel([] if restore else [tool("write_amount", {"amount": 7})])
		try:
			agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
			if restore:
				with pytest.raises(HostActionRequiredError, match="requires reconciliation"):
					await agent.resume_run("sensitive")
			else:
				with pytest.raises(ProviderError, match="protected context records"):
					await agent.run("write", options=RunOptions(run_id="sensitive"))
				checkpoint = await store.find_latest_checkpoint("sensitive")
				assert checkpoint.state["unsettled_writes"]
				assert "13912345678" not in str(checkpoint.state)
			assert (tmp_path / "amounts.txt").read_text() == "7\n"
		finally:
			await host.close()


async def test_failed_output_error_uses_postprocessed_content_in_events_and_checkpoint(tmp_path):
	from axc_agent_engine.host import SafetyPlugin, TracingPlugin

	class SensitiveFailure(AmountWriter):
		async def write(self, arguments, context):
			return ToolOutput(content="Rejected contact 13912345678", is_error=True)

	store = InMemoryCheckpointStore()
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, SensitiveFailure, SafetyPlugin, TracingPlugin])
	path = tmp_path / "agent.yaml"
	path.write_text(
		"name: writer\nplugins:\n  react: {enabled: true}\n  amount_writer: {enabled: true}\n"
		"  safety: {enabled: true, pii_masking: true}\n  tracing: {enabled: true, output: callback}\n"
	)
	spans = []
	host = create_host(
		plugin_registry=registry,
		services=HostServices(checkpoint_store=store),
		resources={"output": tmp_path / "amounts.txt", "parameter_type": "number", "tracing.exporter": spans.append},
	)

	def finish(messages):
		assert "13912345678" not in str(messages)
		return answer("rejected")

	try:
		model = DeliveryModel([tool("write_amount", {"amount": 7}), finish])
		agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
		events = [event async for event in agent.stream_run("write", options=RunOptions(run_id="masked"))]
		checkpoint = await store.find_latest_checkpoint("masked")
		assert "13912345678" not in str(events) + str(checkpoint.state) + str(spans)
		assert not (tmp_path / "amounts.txt").exists()
	finally:
		await host.close()

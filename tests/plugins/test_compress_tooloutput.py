"""Tests for CompressPlugin with ToolOutput (no longer truncates tool results)."""

from unittest.mock import AsyncMock

import pytest

pytestmark = pytest.mark.usefixtures("auxiliary_services")

from axc_agent_engine.adapters.storage.artifact_store import InMemoryArtifactStore
from axc_agent_engine.extensions import PluginContext
from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.resources import ResourceRegistry
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.general.context.compress.plugin import CompressPlugin
from tests.models import TextProvider


class TestCompressPluginPostToolCall:
	@pytest.mark.asyncio
	async def test_noop_returns_same_output(self):
		p = CompressPlugin()
		p.initialize({}, PluginContext())
		ctx = ExecutionContext()
		output = ToolOutput.text("some result")
		result = await p.post_tool_call(ctx, "any_tool", {}, output, 100)
		assert result is output

	@pytest.mark.asyncio
	async def test_noop_for_large_output(self):
		"""CompressPlugin does NOT truncate large ToolOutput."""
		p = CompressPlugin()
		p.initialize({}, PluginContext())
		ctx = ExecutionContext()
		output = ToolOutput.text("x" * 10000)
		result = await p.post_tool_call(ctx, "file_read", {}, output, 50)
		assert result is output
		assert result.content == "x" * 10000

	@pytest.mark.asyncio
	async def test_noop_for_json_output(self):
		p = CompressPlugin()
		p.initialize({}, PluginContext())
		ctx = ExecutionContext()
		output = ToolOutput.json_output({"big": "data" * 1000})
		result = await p.post_tool_call(ctx, "http_request", {}, output, 30)
		assert result is output

	@pytest.mark.asyncio
	async def test_externalizes_large_output_with_artifact_store(self):
		p = CompressPlugin()
		p.initialize({"tool_result": {"artifact_threshold_tokens": 10}}, PluginContext())
		store = InMemoryArtifactStore()
		ctx = ExecutionContext()
		ctx.services.artifact_store = store
		result = await p.post_tool_call(ctx, "file_read", {}, ToolOutput.text("x" * 1000), 30)
		assert result.artifacts
		assert (await store.read_artifact(result.artifacts[0].id, limit=5)).content == "xxxxx"

	@pytest.mark.asyncio
	async def test_externalized_large_output_keeps_summary_and_artifact_refs_for_context(self):
		p = CompressPlugin()
		p.initialize({"tool_result": {"artifact_threshold_tokens": 10}}, PluginContext())
		store = InMemoryArtifactStore()
		ctx = ExecutionContext()
		ctx.services.artifact_store = store
		output = ToolOutput.text("raw payload " * 1000, summary="query succeeded with 42 rows")

		result = await p.post_tool_call(ctx, "business_query", {}, output, 30)

		assert result.artifacts
		assert result.context_view().startswith("raw payload")
		assert result.artifacts[0].id in result.context_view()
		assert result.metadata["externalized"] is True
		assert (await store.read_artifact(result.artifacts[0].id, limit=11)).content == "raw payload"

	@pytest.mark.asyncio
	async def test_post_tool_call_propagates_externalization_failure(self):
		class FailingArtifactStore:
			async def write_text(self, content, metadata=None, *, kind="text", lifetime=None):
				raise RuntimeError("store unavailable")

		p = CompressPlugin()
		p.initialize({"tool_result": {"artifact_threshold_tokens": 10}}, PluginContext())
		ctx = ExecutionContext()
		ctx.services.artifact_store = FailingArtifactStore()
		with pytest.raises(RuntimeError, match="store unavailable"):
			await p.post_tool_call(ctx, "file_read", {}, ToolOutput.text("x" * 1000), 30)

	@pytest.mark.asyncio
	async def test_records_durable_tool_result_for_boundary_and_context(self):
		p = CompressPlugin()
		p.initialize({"durable_tools": {"names": ["external_query"]}}, PluginContext())
		ctx = ExecutionContext()
		output = ToolOutput.text(
			"full result",
			summary="short",
		).with_metadata({"durable_summary": "durable analysis report"})

		await p.post_tool_call(ctx, "external_query", {}, output, 100)
		result = await p.transform_messages([{"role": "user", "content": "next"}], ctx, "next")

		assert any("durable analysis report" in item for item in p._run(ctx)._conversation_buffer)
		assert any("durable analysis report" in msg.get("content", "") for msg in result)


class TestCompressPluginTransformMessages:
	async def test_snip_compact_keeps_full_tool_messages(self):
		"""L1 snip setting is retained for config compatibility but no longer truncates."""
		p = CompressPlugin()
		p.initialize({"tool_result": {"artifact_threshold_tokens": 100}}, PluginContext())
		ctx = ExecutionContext()
		messages = [
			{"role": "system", "content": "sys"},
			{"role": "user", "content": "hi"},
			{"role": "tool", "tool_call_id": "1", "content": "x" * 2000},
		]
		result = await p.transform_messages(messages, ctx)
		tool_msg = next(m for m in result if m["role"] == "tool")
		assert tool_msg["content"] == "x" * 2000

	async def test_micro_compact_still_works(self):
		"""L2 keeps recent rounds and drops old tool messages from the active window."""
		p = CompressPlugin()
		p.initialize({"recent_window": {"rounds": 2}}, PluginContext())
		ctx = ExecutionContext()
		messages = [{"role": "system", "content": "sys"}]
		# Add 5 rounds of user+assistant+tool
		for i in range(5):
			messages.append({"role": "user", "content": f"q{i}"})
			messages.append(
				{
					"role": "assistant",
					"content": f"a{i}",
					"tool_calls": [{"id": f"tc{i}", "function": {"name": "t", "arguments": "{}"}}],
				}
			)
			messages.append({"role": "tool", "tool_call_id": f"tc{i}", "content": "x" * 500})
		result = await p.transform_messages(messages, ctx)
		users = [m["content"] for m in result if m["role"] == "user"]
		assert users == ["q3", "q4"]

	async def test_pinned_tool_result_survives_small_context_budget(self):
		p = CompressPlugin()
		p.initialize(
			{
				"context_window": {"max_input_tokens": 120, "reserve_output_tokens": 20},
				"recent_window": {"rounds": 1},
			},
			PluginContext(),
		)
		ctx = ExecutionContext()
		messages = [{"role": "system", "content": "sys"}]
		for i in range(10):
			messages.append({"role": "user", "content": f"q{i}"})
			messages.append(
				{
					"role": "assistant",
					"content": "",
					"tool_calls": [{"id": f"tc{i}", "function": {"name": "wait_task", "arguments": "{}"}}],
				}
			)
			metadata = {"durable": True, "durable_summary": "关键阶段报告"} if i == 0 else {}
			messages.append({"role": "tool", "tool_call_id": f"tc{i}", "content": f"result{i}", "metadata": metadata})

		result = await p.transform_messages(messages, ctx)

		assert any(msg.get("role") == "tool" and "result0" in msg.get("content", "") for msg in result)

	async def test_transform_messages_propagates_invalid_context_window(self):
		p = CompressPlugin()
		p.initialize({"context_window": {"max_input_tokens": "bad"}}, PluginContext())
		ctx = ExecutionContext()
		with pytest.raises(TypeError):
			(await p.transform_messages([{"role": "user", "content": "next"}], ctx, "next"))

	async def test_empty_messages(self):
		p = CompressPlugin()
		p.initialize({}, PluginContext())
		ctx = ExecutionContext()
		assert (await p.transform_messages([], ctx)) == []

	async def test_no_tool_messages(self):
		p = CompressPlugin()
		p.initialize({}, PluginContext())
		ctx = ExecutionContext()
		messages = [
			{"role": "system", "content": "sys"},
			{"role": "user", "content": "hi"},
			{"role": "assistant", "content": "hello"},
		]
		result = await p.transform_messages(messages, ctx)
		assert result == messages


class TestCompressPluginSummary:
	@pytest.mark.asyncio
	async def test_summary_generation(self):
		mock_llm = AsyncMock()
		mock_llm.ask = AsyncMock(return_value="This is a summary")
		plugin_ctx = PluginContext(utility_model=TextProvider(mock_llm.ask))
		p = CompressPlugin()
		p.initialize({"summary": {"after_rounds": 2}}, plugin_ctx)
		ctx = ExecutionContext()
		# Simulate rounds
		await p.on_round_end(ctx, "user msg 1", "assistant msg 1", [])
		await p.on_round_end(ctx, "user msg 2", "assistant msg 2", [])
		assert p._run(ctx)._summary == "This is a summary"

	@pytest.mark.asyncio
	async def test_summary_applied_to_messages(self):
		p = CompressPlugin()
		p.initialize({}, PluginContext())
		ctx = ExecutionContext()
		p._run(ctx)._summary = "Previous conversation summary"
		messages = [
			{"role": "system", "content": "sys"},
			{"role": "user", "content": "old"},
			{"role": "assistant", "content": "old reply"},
			{"role": "user", "content": "new"},
			{"role": "assistant", "content": "new reply"},
		]
		result = await p.transform_messages(messages, ctx)
		# 应该注入摘要
		summary_msgs = [m for m in result if "摘要" in m.get("content", "")]
		assert len(summary_msgs) == 1

	@pytest.mark.asyncio
	async def test_no_summary_without_utility_model(self):
		p = CompressPlugin()
		p.initialize({"summary": {"after_rounds": 1}}, PluginContext())
		ctx = ExecutionContext()
		with pytest.raises(ValueError, match="requires a utility model"):
			await p.on_round_end(ctx, "msg", "reply", [])
		assert p._run(ctx)._summary == ""

	@pytest.mark.asyncio
	async def test_summary_failure_is_visible(self):
		mock_llm = AsyncMock()
		mock_llm.ask = AsyncMock(side_effect=RuntimeError("LLM down"))
		plugin_ctx = PluginContext(utility_model=TextProvider(mock_llm.ask))
		p = CompressPlugin()
		p.initialize({"summary": {"after_rounds": 1}}, plugin_ctx)
		ctx = ExecutionContext()
		with pytest.raises(RuntimeError, match="LLM down"):
			await p.on_round_end(ctx, "msg1", "reply1", [])
		assert ctx.runtime.pending_events[-1].type.value == "context_compaction_failed"
		assert p._run(ctx)._conversation_buffer == ["User: msg1", "Assistant: reply1"]


class TestCompressPluginRecall:
	@pytest.mark.asyncio
	async def test_writes_round_to_recall_resource(self):
		class RecallResource:
			def search(self, query, top_k):
				return []

			def __init__(self):
				self.writes = []

			async def add_texts(self, texts, metadata):
				self.writes.append((texts, metadata))

		resource = RecallResource()
		ctx = PluginContext(resources=ResourceRegistry({"context_recall": resource}))
		p = CompressPlugin()
		p.initialize({"recall": {"resource": "context_recall"}}, ctx)
		await p.on_round_end(ExecutionContext(), "hello", "world", [])
		assert resource.writes[0][0] == ["hello", "world"]

	async def test_reads_sync_recall_resource(self):
		class RecallResource:
			def add_texts(self, texts, metadata):
				pass

			def search(self, query, top_k=12):
				return [
					{"text": f"found {query}", "score": 1.0, "metadata": {"scope": {"agent": "", "session": "test"}}},
					{"text": "other-person", "score": 1.0, "metadata": {"scope": {"agent": "", "session": "other"}}},
					{"text": "legacy-unscoped", "score": 1.0, "metadata": {}},
				]

		ctx = PluginContext(resources=ResourceRegistry({"context_recall": RecallResource()}))
		p = CompressPlugin()
		p.initialize({"recall": {"resource": "context_recall"}}, ctx)
		context = ExecutionContext()
		context.state.metadata["session_id"] = "test"
		result = await p.transform_messages([{"role": "user", "content": "python"}], context, "python")
		assert any("found python" in m.get("content", "") for m in result)
		assert "other-person" not in str(result) and "legacy-unscoped" not in str(result)

	async def test_reads_async_recall_resource(self):
		class RecallResource:
			def add_texts(self, texts, metadata):
				pass

			async def search(self, query, top_k=12):
				return [
					{
						"text": f"async found {query}",
						"score": 1.0,
						"metadata": {"scope": {"agent": "", "session": "test"}},
					}
				]

		ctx = PluginContext(resources=ResourceRegistry({"context_recall": RecallResource()}))
		p = CompressPlugin()
		p.initialize({"recall": {"resource": "context_recall"}}, ctx)
		context = ExecutionContext()
		context.state.metadata["session_id"] = "test"
		result = await p.transform_messages([{"role": "user", "content": "python"}], context, "python")
		assert any("async found python" in m.get("content", "") for m in result)


class TestSafetyPluginWithToolOutput:
	@pytest.mark.asyncio
	async def test_pii_masking_on_tooloutput_text(self):
		from axc_agent_engine.plugins.general.governance.safety.plugin import SafetyPlugin

		p = SafetyPlugin()
		p.initialize({"pii_masking": True}, None)
		output = ToolOutput.text("Contact: 13912345678")
		result = await p.post_tool_call(None, "t", {}, output, 0)
		assert "12345678" not in result.content
		assert "139" in result.content

	@pytest.mark.asyncio
	async def test_pii_masking_on_summary(self):
		from axc_agent_engine.plugins.general.governance.safety.plugin import SafetyPlugin

		p = SafetyPlugin()
		p.initialize({"pii_masking": True}, None)
		output = ToolOutput(content="data", content_type="text", summary="Phone: 13812345678")
		result = await p.post_tool_call(None, "t", {}, output, 0)
		assert "12345678" not in result.summary

	@pytest.mark.asyncio
	async def test_no_masking_when_disabled(self):
		from axc_agent_engine.plugins.general.governance.safety.plugin import SafetyPlugin

		p = SafetyPlugin()
		p.initialize({"pii_masking": False}, None)
		output = ToolOutput.text("13912345678")
		result = await p.post_tool_call(None, "t", {}, output, 0)
		assert result.content == "13912345678"

	@pytest.mark.asyncio
	async def test_json_content_not_masked(self):
		"""PII masking only applies to str content."""
		from axc_agent_engine.plugins.general.governance.safety.plugin import SafetyPlugin

		p = SafetyPlugin()
		p.initialize({"pii_masking": True}, None)
		output = ToolOutput.json_output({"phone": "13912345678"})
		result = await p.post_tool_call(None, "t", {}, output, 0)
		# JSON content is dict, not str, so masking doesn't apply
		assert result.content["phone"] == "13912345678"

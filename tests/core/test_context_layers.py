"""Tests for context management layers."""

import pytest

pytestmark = pytest.mark.usefixtures("auxiliary_services")

from axc_agent_engine.adapters.storage.artifact_store import InMemoryArtifactStore
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.general.context.compress.context.normalizer import normalize_messages, public_message
from axc_agent_engine.plugins.general.context.compress.context.packer import pack_context
from axc_agent_engine.plugins.general.context.compress.context.recall import (
	local_recall,
	read_recall_resource,
	write_recall_resource,
)
from axc_agent_engine.plugins.general.context.compress.context.recent_window import select_recent_window
from axc_agent_engine.plugins.general.context.compress.context.scoring import keyword_score
from axc_agent_engine.plugins.general.context.compress.context.summarizer import SessionSummarizer, summary_message
from axc_agent_engine.plugins.general.context.compress.context.tool_result import (
	externalize_large_tool_output,
)
from axc_agent_engine.plugins.general.context.compress.context.tool_summary import (
	ToolObservation,
	ToolSummaryService,
	observation_from_output,
	tool_summaries_message,
)
from tests.models import TextProvider, scripted_text_model


class TestNormalizeMessages:
	def test_keeps_empty_text_message(self):
		result = normalize_messages([{"role": "user", "content": "   "}])
		assert result[0]["content"] == "   "

	def test_keeps_assistant_tool_call_without_content(self):
		result = normalize_messages([{"role": "assistant", "tool_calls": [{"id": "x"}]}])
		assert len(result) == 1
		assert result[0]["role"] == "assistant"

	def test_rejects_tool_result_without_call_id(self):
		with pytest.raises(ValueError, match="tool_call_id"):
			normalize_messages([{"role": "tool", "content": "orphan"}])

	def test_fills_metadata(self):
		result = normalize_messages([{"role": "user", "content": "hello world"}])
		assert result[0]["round"] == 1
		assert result[0]["token_estimate"] >= 1
		assert result[0]["created_at"] == 0

	def test_public_message_strips_internal_metadata(self):
		message = {"role": "user", "content": "hi", "round": 1, "token_estimate": 1}
		assert public_message(message) == {"role": "user", "content": "hi"}


class TestToolResultManagement:
	@pytest.mark.asyncio
	async def test_externalizes_large_tool_output(self):
		store = InMemoryArtifactStore()
		output = ToolOutput.text("x" * 2000)
		result = await externalize_large_tool_output(output, store, artifact_threshold_tokens=20)
		assert result.artifacts
		assert (await store.read_artifact(result.artifacts[0].id, limit=10)).content == "x" * 10

	@pytest.mark.asyncio
	async def test_externalize_noops_without_store(self):
		output = ToolOutput.text("x" * 2000)
		result = await externalize_large_tool_output(output, None, artifact_threshold_tokens=20)
		assert result is output


class TestRecentWindow:
	def test_keeps_system_and_recent_rounds(self):
		messages = normalize_messages(
			[
				{"role": "system", "content": "sys"},
				{"role": "user", "content": "old"},
				{"role": "assistant", "content": "old reply"},
				{"role": "user", "content": "new"},
				{"role": "assistant", "content": "new reply"},
			]
		)
		result = select_recent_window(messages, rounds=1)
		assert [m["content"] for m in result] == ["sys", "new", "new reply"]

	def test_keeps_tool_call_pair(self):
		messages = normalize_messages(
			[
				{"role": "user", "content": "q1"},
				{"role": "assistant", "content": "", "tool_calls": [{"id": "call-1"}]},
				{"role": "tool", "tool_call_id": "call-1", "content": "tool result"},
				{"role": "user", "content": "q2"},
			]
		)
		result = select_recent_window(messages, rounds=1)
		assert any(m.get("tool_call_id") == "call-1" for m in result) is False
		result = select_recent_window(messages, rounds=2)
		assert any(m.get("tool_call_id") == "call-1" for m in result)


class TestPacker:
	def test_strips_internal_metadata(self):
		messages = normalize_messages([{"role": "user", "content": "hi"}])
		result = pack_context(messages, max_input_tokens=100, reserve_output_tokens=10)
		assert result.messages == [{"role": "user", "content": "hi"}]

	def test_always_keeps_last_user(self):
		messages = normalize_messages(
			[
				{"role": "user", "content": "old" * 1000},
				{"role": "user", "content": "current"},
			]
		)
		result = pack_context(messages, max_input_tokens=20, reserve_output_tokens=5)
		assert result.messages == [{"role": "user", "content": "current"}]
		assert result.estimated_tokens <= 15

	def test_keeps_tool_call_group_atomic(self):
		messages = normalize_messages(
			[
				{"role": "user", "content": "old"},
				{"role": "assistant", "content": "", "tool_calls": [{"id": "tc-1"}]},
				{"role": "tool", "tool_call_id": "tc-1", "content": "tool result"},
				{"role": "user", "content": "current"},
			]
		)
		result = pack_context(messages, max_input_tokens=100, reserve_output_tokens=5)
		call_ids = {call["id"] for message in result.messages for call in message.get("tool_calls", [])}
		tool_ids = {message.get("tool_call_id") for message in result.messages if message.get("role") == "tool"}
		assert call_ids == tool_ids == {"tc-1"}

	def test_drops_oversized_tool_call_group_atomic(self):
		messages = normalize_messages(
			[
				{"role": "user", "content": "old"},
				{"role": "assistant", "content": "", "tool_calls": [{"id": "tc-1"}]},
				{"role": "tool", "tool_call_id": "tc-1", "content": "x" * 1000},
				{"role": "user", "content": "current"},
			]
		)
		result = pack_context(messages, max_input_tokens=30, reserve_output_tokens=5)
		assert not any(message.get("tool_calls") for message in result.messages)
		assert not any(message.get("role") == "tool" for message in result.messages)
		assert result.messages[-1]["content"] == "current"
		assert result.estimated_tokens <= 25

	def test_keeps_system_last_user_and_durable_context(self):
		messages = normalize_messages(
			[
				{"role": "system", "content": "system"},
				{"role": "user", "content": "old" * 100},
				{"role": "assistant", "content": "durable", "metadata": {"durable": True}},
				{"role": "user", "content": "current"},
			]
		)
		result = pack_context(messages, max_input_tokens=30, reserve_output_tokens=5)
		assert [message["content"] for message in result.messages] == ["system", "durable", "current"]
		assert result.estimated_tokens <= 25

	def test_required_context_over_budget_fails_explicitly(self):
		messages = normalize_messages(
			[
				{"role": "system", "content": "s" * 100},
				{"role": "user", "content": "u" * 100},
			]
		)
		with pytest.raises(ValueError, match="budget"):
			pack_context(messages, max_input_tokens=20, reserve_output_tokens=5)


class TestRecall:
	def test_keyword_score(self):
		assert keyword_score("python tests", "python code") == 0.5

	def test_local_recall_returns_relevant_items(self):
		messages = normalize_messages(
			[
				{"role": "user", "content": "python testing details"},
				{"role": "assistant", "content": "unrelated"},
			]
		)
		result = local_recall(messages, "python", top_k=3, token_limit=100)
		assert result[0].text == "python testing details"

	def test_local_recall_skips_system_and_token_overflow(self):
		messages = normalize_messages(
			[
				{"role": "system", "content": "python"},
				{"role": "assistant", "content": "python", "token_estimate": 100},
				{"role": "user", "content": "python durable", "pinned": True, "token_estimate": 1},
			]
		)
		result = local_recall(messages, "python", top_k=5, token_limit=2)
		assert [item.text for item in result] == ["python durable"]

	async def test_read_sync_recall_resource(self):
		class Resource:
			def search(self, query, top_k=1):
				return [{"text": query, "score": 0.9}]

		result = await read_recall_resource(Resource(), "hello", top_k=1)
		assert result[0].text == "hello"

	@pytest.mark.parametrize(
		"value", [None, {}, ["raw"], [{"content": "c", "score": 1}], [{"text": "x", "score": "1"}]]
	)
	async def test_invalid_recall_output_is_rejected(self, value):
		class Resource:
			def search(self, query, top_k):
				return value

		with pytest.raises(TypeError, match="Recall"):
			(await read_recall_resource(Resource(), "q", 1))

	async def test_read_async_recall_resource(self):
		class Resource:
			async def search(self, query, top_k=1):
				return [{"text": query, "score": 0.9}]

		result = await read_recall_resource(Resource(), "async hello", top_k=1)
		assert result[0].text == "async hello"

	@pytest.mark.asyncio
	async def test_read_async_recall_resource_inside_running_loop(self):
		class Resource:
			async def search(self, query, top_k=1):
				return [{"text": query, "score": 0.9}]

		result = await read_recall_resource(Resource(), "loop hello", top_k=1)
		assert result[0].text == "loop hello"

	@pytest.mark.asyncio
	async def test_write_recall_resource(self):
		class Resource:
			def __init__(self):
				self.written = []

			async def add_texts(self, texts, metadata):
				self.written.append((texts, metadata))

		resource = Resource()
		await write_recall_resource(resource, ["text"], [{"round": 1}])
		assert resource.written == [(["text"], [{"round": 1}])]

	@pytest.mark.asyncio
	async def test_write_recall_resource_rejects_invalid_resource_and_skips_empty_batch(self):
		for resource in (None, object()):
			with pytest.raises(AttributeError):
				await write_recall_resource(resource, ["text"], [{}])

		class Resource:
			def __init__(self):
				self.called = False

			def add_texts(self, texts, metadata):
				self.called = True

		resource = Resource()
		await write_recall_resource(resource, [], [])
		assert resource.called is False


class TestToolSummary:
	@pytest.mark.asyncio
	async def test_tool_summary_empty_utility_failure_and_truncation(self):
		service = ToolSummaryService(max_chars=10, max_observations=1)
		assert await service.summarize(None, []) == ""

		@scripted_text_model
		class BrokenLLM:
			async def ask(self, prompt):
				raise RuntimeError("down")

		with pytest.raises(RuntimeError, match="down"):
			await service.summarize(BrokenLLM(), [ToolObservation(name="tool", arguments={}, result="result")])
		with pytest.raises(ValueError, match="requires a utility model"):
			await service.summarize(None, [ToolObservation(name="tool", arguments={}, result="result")])

	def test_tool_summary_message_filters_blank_and_observation_from_output(self):
		assert tool_summaries_message(["", " a "]) == {"role": "system", "content": "[工具摘要]\n- a"}
		assert tool_summaries_message(["", "  "]) is None
		output = ToolOutput.text("large", summary="short").with_metadata({"durable_summary": "durable"})
		obs = observation_from_output("agent_call", {"q": 1}, output, 9)
		assert obs.name == "agent_call"
		assert obs.result == "durable"
		assert "[ok, 9ms]" in obs.compact()


class TestSummarizer:
	@pytest.mark.asyncio
	async def test_generates_summary(self, mock_llm):
		summarizer = SessionSummarizer(max_tokens=50)
		result = await summarizer.generate(TextProvider(mock_llm.ask), ["user: hi"])
		assert result == "test response"

	@pytest.mark.asyncio
	async def test_propagates_summary_failure(self):
		@scripted_text_model
		class LLM:
			async def ask(self, prompt):
				raise RuntimeError("down")

		summarizer = SessionSummarizer()
		with pytest.raises(RuntimeError, match="down"):
			await summarizer.generate(LLM(), ["a"])
		assert summarizer.state.content == ""

	def test_summary_message(self):
		assert summary_message("done") == {"role": "system", "content": "[会话历史摘要]\ndone"}

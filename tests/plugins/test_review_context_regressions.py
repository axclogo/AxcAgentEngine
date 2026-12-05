"""Review context selection from semantic invariants. 按语义约束复现上下文选择缺陷。"""

from axc_agent_engine.extensions import PluginContext
from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.host import CompressPlugin
from axc_agent_engine.plugins.general.context.compress.context.file_cache import FileReadCache
from axc_agent_engine.plugins.general.context.compress.context.recall import local_recall


async def test_pin_last_tool_keeps_entire_assistant_batch_in_old_round():
	plugin = CompressPlugin()
	plugin.initialize({"recent_window": {"rounds": 1}, "recall": {"enabled": False}}, PluginContext())
	messages = [
		{"role": "user", "content": "old"},
		{
			"role": "assistant",
			"content": "",
			"tool_calls": [
				{"id": "a", "type": "function", "function": {"name": "read", "arguments": "{}"}},
				{"id": "b", "type": "function", "function": {"name": "read", "arguments": "{}"}},
			],
		},
		{"role": "tool", "tool_call_id": "a", "content": "first result"},
		{"role": "tool", "tool_call_id": "b", "content": "second result", "metadata": {"durable": True}},
		{"role": "user", "content": "new"},
	]
	result = await plugin.transform_messages(messages, ExecutionContext())
	assert [message["tool_call_id"] for message in result if message["role"] == "tool"] == ["a", "b"]
	assert len(next(message for message in result if message["role"] == "assistant")["tool_calls"]) == 2


def test_recall_spends_budget_after_ranking_not_on_earliest_message():
	messages = [
		{"role": "user", "content": "unrelated", "token_estimate": 4},
		{"role": "assistant", "content": "needle evidence", "token_estimate": 4},
	]
	assert [item.text for item in local_recall(messages, "needle", 1, 4)] == ["needle evidence"]


def test_disabled_file_cache_does_not_restore_older_boundary_entries():
	cache = FileReadCache(max_files=0)
	cache.load([{"path": "file.txt", "text": "cached"}])
	assert cache.dump() == [] and cache.message() is None

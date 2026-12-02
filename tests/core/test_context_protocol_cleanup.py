"""Reject malformed protocol messages without losing valid empty results. 拒绝畸形协议消息，不丢失合法空结果。"""

import pytest

from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.general.context.compress.plugin import CompressPlugin
from axc_agent_engine.plugins.runtime.agent_runtime.plugin_manager import PluginManager
from axc_agent_engine.plugins.runtime.model_runtime.caller import LLMCaller
from tests.engine.test_engine_task_lifecycle import SequenceLLMProvider, _response


def compression():
	plugin = CompressPlugin()
	plugin.initialize({"recall": {"enabled": False}}, PluginContext())
	return PluginManager([plugin])


@pytest.mark.parametrize(
	"message,error",
	[
		({"content": "missing role"}, ValueError),
		({"role": "invented", "content": "must not become user"}, ValueError),
		({"role": "tool", "content": "missing id"}, ValueError),
		({"role": "tool", "tool_call_id": 1, "content": "wrong id"}, ValueError),
	],
)
async def test_invalid_messages_fail_before_provider_dispatch(message, error):
	with pytest.raises(error):
		(await compression().transform_messages([message], ExecutionContext(), ""))


async def test_empty_tool_result_survives_compression_into_actual_provider_request():
	manager, ctx = compression(), ExecutionContext()
	model = SequenceLLMProvider([_response("done")])
	history = [
		{"role": "user", "content": "read"},
		{
			"role": "assistant",
			"tool_calls": [{"id": "call", "type": "function", "function": {"name": "read", "arguments": "{}"}}],
		},
		{"role": "tool", "name": "read", "tool_call_id": "call", "content": ""},
	]
	messages = await manager.transform_messages(history, ctx, "read")
	await LLMCaller(model, None, manager).call(ctx, messages, None)
	assert model.calls[0][-1] == history[-1]
	assert model.calls[0][-2]["tool_calls"][0]["id"] == "call"


@pytest.mark.parametrize("method", ["context_view", "display_view", "durable_summary"])
def test_removed_truncation_argument_is_not_silently_ignored(method):
	with pytest.raises(TypeError, match="max_chars"):
		getattr(ToolOutput.text("complete"), method)(max_chars=1)


def test_non_mapping_message_is_not_silently_discarded():
	from axc_agent_engine.plugins.general.context.compress.context.normalizer import normalize_messages

	with pytest.raises(TypeError, match="mapping"):
		normalize_messages([None])

"""Parameterized boundary coverage for the engine redesign."""

import pytest

from axc_agent_engine.extensions.resources import ResourceRegistry
from axc_agent_engine.plugins.general.context.compress.context.normalizer import normalize_messages, public_message
from axc_agent_engine.plugins.general.context.compress.context.packer import pack_context
from axc_agent_engine.plugins.general.context.compress.context.recent_window import select_recent_window
from axc_agent_engine.plugins.runtime.agent_runtime.input import PassthroughInputProvider


def test_resource_registry_returns_independent_mapping():
	name = "resource"
	value = {"index": 1}
	registry = ResourceRegistry({name: value})
	assert registry.require(name) is value
	assert registry.names() == (name,)
	copied = registry.as_dict()
	copied[name] = None
	assert registry.require(name) is value


@pytest.mark.asyncio
async def test_passthrough_input_copies_nested_metadata():
	messages = [{"role": "user", "content": "message", "metadata": {"i": 1}}]
	result = await PassthroughInputProvider().process(messages, {})
	assert result.messages == messages
	assert result.messages is not messages
	result.messages[0]["metadata"]["i"] = -1
	assert messages[0]["metadata"]["i"] == 1


@pytest.mark.parametrize("role", ["user", "assistant", "system", "developer", "invalid"])
def test_normalizer_public_message_roles(role):
	message = {"role": role, "content": "content"}
	if role == "invalid":
		with pytest.raises(ValueError, match="invalid role"):
			normalize_messages([message])
		return
	result = normalize_messages([message])
	assert len(result) == 1
	assert result[0]["role"] == role
	assert result[0]["token_estimate"] >= 1
	assert set(public_message(result[0])) == {"role", "content"}


@pytest.mark.parametrize("total_rounds,keep_rounds", [(0, 1), (5, 0), (5, 1), (5, 3), (5, 5), (5, 6)])
def test_recent_window_boundaries(total_rounds, keep_rounds):
	messages = []
	for round_no in range(total_rounds):
		messages.append({"role": "user", "content": f"u{round_no}"})
		messages.append({"role": "assistant", "content": f"a{round_no}"})
	normalized = normalize_messages(messages)
	result = select_recent_window(normalized, keep_rounds)
	users = [m["content"] for m in result if m["role"] == "user"]
	expected = [f"u{i}" for i in range(max(0, total_rounds - keep_rounds), total_rounds)]
	assert users == expected


@pytest.mark.parametrize("history_size", [1, 200])
def test_pack_context_keeps_required_messages(history_size):
	old = "old " * history_size
	current = "current"
	messages = normalize_messages(
		[
			{"role": "system", "content": "sys"},
			{"role": "user", "content": old},
			{"role": "assistant", "content": old},
			{"role": "user", "content": current},
		]
	)
	result = pack_context(messages, max_input_tokens=80, reserve_output_tokens=20)
	assert result.messages[0]["role"] == "system"
	assert result.messages[-1]["content"] == current
	assert len(result.messages) == (4 if history_size == 1 else 2)

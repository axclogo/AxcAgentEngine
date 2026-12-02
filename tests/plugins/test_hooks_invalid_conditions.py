"""Invalid hooks fail explicitly and preserve implementation errors. 非法钩子明确失败并保留实现错误。"""

import pytest

from axc_agent_engine.plugins.general.integration.hooks import plugin as hooks


@pytest.mark.parametrize("condition", ["bad(", "eval('x')", "arguments.get(key='x')"])
def test_invalid_condition_configuration_fails_during_initialization(condition):
	with pytest.raises(ValueError):
		hooks.HooksPlugin().initialize(
			{"rules": [{"event": "pre_tool_call", "action": "reject", "condition": condition}]}, None
		)


@pytest.mark.parametrize(
	"condition",
	[
		"not " * 20 + "True",
		"arguments.__class__",
		"arguments[key]",
		"1 + 2",
		"tool_name is None",
		"[x for x in []]",
	],
)
async def test_unsupported_expression_never_silently_skips_reject_rule(condition):
	plugin = hooks.HooksPlugin()
	plugin.initialize({"rules": [{"event": "pre_tool_call", "action": "reject", "condition": condition}]}, None)
	with pytest.raises(ValueError, match="evaluation failed"):
		await plugin.pre_tool_call(None, "tool", {})


@pytest.mark.parametrize(
	"rule",
	[
		{"event": "unknown", "action": "log"},
		{"event": "pre_tool_call", "action": "notify"},
		{"event": "pre_tool_call", "action": "reject", "condition": None},
		{"event": "pre_tool_call", "action": "reject", "params": []},
		{"event": "pre_tool_call", "action": "transform", "params": {"set": []}},
		{"event": "pre_llm_call", "action": "filter_tools", "params": {"allowed": "tool"}},
		{"event": "on_error", "action": "notify"},
	],
)
def test_malformed_rules_fail_at_initialization(rule):
	with pytest.raises(ValueError):
		hooks.HooksPlugin().initialize({"rules": [rule]}, None)


def test_unknown_internal_errors_propagate_unchanged(monkeypatch):
	error = RuntimeError("internal defect")

	def fail(*args, **kwargs):
		raise error

	monkeypatch.setattr(hooks, "_eval_node", fail)
	with pytest.raises(RuntimeError) as caught:
		hooks._safe_eval_condition("True", {})
	assert caught.value is error


def test_boolean_short_circuit_preserves_valid_guard_conditions():
	assert hooks._safe_eval_condition("arguments.get('x') == None or arguments['x'] > 0", {"arguments": {}})
	assert not hooks._safe_eval_condition("False and missing", {})

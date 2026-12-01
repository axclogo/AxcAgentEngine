"""Hooks 插件 — 声明式规则拦截/转换/日志"""

import ast
import logging
import operator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from axc_agent_engine.extensions.base import BasePlugin, PreToolCallDecision
from axc_agent_engine.extensions.errors import ConfigValueError
from axc_agent_engine.kernel import load_manifest
from axc_agent_engine.plugins.hooks.config_schema import HOOKS_CONFIG_SCHEMA

if TYPE_CHECKING:
	from axc_agent_engine.extensions.context import PluginContext
	from axc_agent_engine.extensions.execution import ExecutionContext
	from axc_agent_engine.extensions.tool_output import ToolOutput

logger = logging.getLogger(__name__)


class HooksPlugin(BasePlugin):
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	priority = 5
	config_schema = HOOKS_CONFIG_SCHEMA
	tool_declarations = ()
	capability_declarations = ()

	def initialize(self, config: dict, plugin_ctx: "PluginContext") -> None:
		self._rules: list[dict] = config.get("rules", [])
		if type(self._rules) is not list:
			raise ConfigValueError("hooks rules must be an array")
		for rule in self._rules:
			_validate_rule(rule)

	async def pre_tool_call(
		self, exec_ctx: "ExecutionContext", tool_name: str, arguments: dict
	) -> tuple[bool, dict] | PreToolCallDecision:
		for rule in self._rules:
			if rule.get("event") != "pre_tool_call":
				continue
			condition = rule.get("condition", "")
			eval_ctx = {"tool_name": tool_name, "arguments": arguments}
			if condition and not _safe_eval_condition(condition, eval_ctx):
				continue
			action = rule.get("action", "")
			if action == "reject":
				msg = rule.get("params", {}).get("message", "Operation rejected by rule")
				logger.info(f"[hooks] REJECT: {msg}")
				return PreToolCallDecision(False, arguments, self.name, msg, "tool.rejected_by_hooks")
			if action == "transform":
				set_fields = rule.get("params", {}).get("set", {})
				if set_fields:
					arguments = {**arguments, **set_fields}
		return True, arguments

	def pre_llm_call(
		self, exec_ctx: "ExecutionContext", messages: list[dict], tools: list[dict] | None = None
	) -> tuple[list[dict], list[dict] | None]:
		for rule in self._rules:
			if rule.get("event") != "pre_llm_call":
				continue
			condition = rule.get("condition", "")
			if condition and not _safe_eval_condition(condition, {}):
				continue
			action = rule.get("action", "")
			if action == "inject":
				content = rule.get("params", {}).get("content", "")
				if content:
					messages = list(messages) + [{"role": "system", "content": content}]
			if action == "filter_tools":
				allowed = rule.get("params", {}).get("allowed", [])
				if allowed and tools:
					tools = [t for t in tools if t.get("function", {}).get("name", t.get("name", "")) in allowed]
		return messages, tools

	async def on_error(self, exec_ctx: "ExecutionContext", error: Exception) -> None:
		for rule in self._rules:
			if rule.get("event") != "on_error":
				continue
			action = rule.get("action", "")
			if action == "log":
				logger.info(f"[hooks:error] {error}")
			elif action == "notify":
				self._fire_notify(rule, {"event": "on_error", "error": str(error)})

	async def on_plan_created(self, exec_ctx: "ExecutionContext", plan_info: dict) -> None:
		"""Plan creation event 计划创建事件"""
		for rule in self._rules:
			if rule.get("event") != "on_plan_created":
				continue
			action = rule.get("action", "")
			if action == "log":
				logger.info(f"[hooks:plan_created] {plan_info}")
			elif action == "notify":
				self._fire_notify(rule, {"event": "on_plan_created", **(plan_info or {})})

	async def on_step_completed(self, exec_ctx: "ExecutionContext", step_info: dict) -> None:
		"""Step completion event 步骤完成事件"""
		for rule in self._rules:
			if rule.get("event") != "on_step_completed":
				continue
			action = rule.get("action", "")
			if action == "log":
				logger.info(f"[hooks:step_completed] {step_info}")
			elif action == "notify":
				self._fire_notify(rule, {"event": "on_step_completed", **(step_info or {})})

	def _fire_notify(self, rule: dict, payload: dict) -> None:
		"""Dispatch a notification action.
		触发 NOTIFY 动作"""
		callback = rule.get("params", {}).get("callback")
		if not callable(callback):
			raise ConfigValueError("hooks notify action requires params.callback")
		callback(payload)

	async def post_tool_call(
		self, exec_ctx: "ExecutionContext", tool_name: str, arguments: dict, result: "ToolOutput", duration_ms: int = 0
	) -> "ToolOutput":
		for rule in self._rules:
			if rule.get("event") != "post_tool_call":
				continue
			condition = rule.get("condition", "")
			result_str = result.context_view()
			eval_ctx = {"tool_name": tool_name, "arguments": arguments, "result": result_str}
			if condition and not _safe_eval_condition(condition, eval_ctx):
				continue
			action = rule.get("action", "")
			if action == "log":
				logger.info(f"[hooks:audit] tool={tool_name} duration={duration_ms}ms")
		return result


_SAFE_OPS = {
	ast.Eq: operator.eq,
	ast.NotEq: operator.ne,
	ast.Lt: operator.lt,
	ast.LtE: operator.le,
	ast.Gt: operator.gt,
	ast.GtE: operator.ge,
	ast.In: lambda a, b: a in b,
	ast.NotIn: lambda a, b: a not in b,
}

_MAX_EVAL_DEPTH = 10
_ALLOWED_TYPES = (str, int, float, bool, list, dict, type(None))


def _safe_eval_condition(condition: str, context: dict) -> bool:
	"""Evaluate a restricted conditional expression.
	安全求值条件表达式。

	        支持语法：比较（==, !=, <, >, in, not in）、布尔运算（and, or, not）、
	        字符串方法（startswith, endswith, get）、下标访问和常量。"""
	if len(condition) > 500:
		raise ValueError(f"hooks condition is too long: {len(condition)} chars")
	if not isinstance(context, dict) or any(not isinstance(value, _ALLOWED_TYPES) for value in context.values()):
		raise TypeError("hooks condition context contains an unsupported type")
	try:
		tree = _validate_condition_syntax(condition)
		return bool(_eval_node(tree.body, context, depth=0))
	except (SyntaxError, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
		raise ValueError(f"hooks condition evaluation failed: {condition}") from exc


def _eval_node(node: ast.AST, ctx: dict, depth: int = 0) -> Any:
	if depth > _MAX_EVAL_DEPTH:
		raise ValueError("hooks condition exceeds maximum depth")
	if isinstance(node, ast.Constant):
		return node.value
	if isinstance(node, ast.List):
		return [_eval_node(el, ctx, depth + 1) for el in node.elts]
	if isinstance(node, ast.Name):
		return ctx[node.id]
	if isinstance(node, ast.Compare):
		left = _eval_node(node.left, ctx, depth + 1)
		for op_node, comp in zip(node.ops, node.comparators):
			right = _eval_node(comp, ctx, depth + 1)
			fn = _SAFE_OPS.get(type(op_node))
			if fn is None:
				raise ValueError("hooks condition uses an unsupported comparison")
			if not fn(left, right):
				return False
			left = right
		return True
	if isinstance(node, ast.BoolOp):
		values = (_eval_node(v, ctx, depth + 1) for v in node.values)
		if isinstance(node.op, ast.And):
			return all(values)
		return any(values)
	if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
		return not _eval_node(node.operand, ctx, depth + 1)
	if isinstance(node, ast.Call):
		return _eval_call(node, ctx, depth)
	if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
		obj = _eval_node(node.value, ctx, depth + 1)
		key = node.slice.value
		if isinstance(obj, dict):
			return obj[key]
		if isinstance(obj, list):
			if type(key) is not int:
				raise TypeError("List subscript must be an integer")
			return obj[key]
	raise ValueError(f"hooks condition uses unsupported syntax: {type(node).__name__}")


def _eval_call(node: ast.Call, ctx: dict, depth: int) -> Any:
	if not isinstance(node.func, ast.Attribute) or node.keywords:
		raise ValueError("hooks condition uses unsupported call")
	obj = _eval_node(node.func.value, ctx, depth + 1)
	method = node.func.attr
	if method not in _ALLOWED_METHODS or obj is None:
		raise ValueError("hooks condition uses unsupported method or object")
	args = [_eval_node(arg, ctx, depth + 1) for arg in node.args]
	return getattr(obj, method)(*args)


_ACTIONS = {
	"pre_tool_call": {"reject", "transform"},
	"pre_llm_call": {"inject", "filter_tools"},
	"post_tool_call": {"log"},
	"on_error": {"log", "notify"},
	"on_plan_created": {"log", "notify"},
	"on_step_completed": {"log", "notify"},
}


def _validate_rule(rule: dict[str, Any]) -> None:
	if not isinstance(rule, dict):
		raise ConfigValueError("hooks rule must be an object")
	condition = rule.get("condition", "")
	if not isinstance(condition, str):
		raise ConfigValueError("hooks condition must be a string")
	if condition:
		_validate_condition_syntax(condition)
	event, action = rule.get("event"), rule.get("action")
	if not isinstance(event, str) or not isinstance(action, str) or action not in _ACTIONS.get(event, set()):
		raise ConfigValueError("hooks rule uses an unsupported event/action combination")
	params = rule.get("params", {})
	if not isinstance(params, dict):
		raise ConfigValueError("hooks params must be an object")
	if action == "notify" and not callable(params.get("callback")):
		raise ConfigValueError("hooks notify action requires params.callback to be callable")
	if action == "transform" and type(params.get("set", {})) is not dict:
		raise ConfigValueError("hooks transform params.set must be an object")
	if action == "filter_tools" and (
		type(params.get("allowed", [])) is not list or any(type(x) is not str for x in params.get("allowed", []))
	):
		raise ConfigValueError("hooks filter_tools params.allowed must be a string array")
	if action in {"inject", "reject"} and not isinstance(
		params.get("content" if action == "inject" else "message", ""), str
	):
		raise ConfigValueError("hooks inject/reject content must be a string")


_ALLOWED_METHODS = {"startswith", "endswith", "get"}


def _validate_condition_syntax(condition: str) -> ast.Expression:
	if len(condition) > 500:
		raise ValueError(f"hooks condition is too long: {len(condition)} chars")
	try:
		tree = ast.parse(condition.strip(), mode="eval")
	except SyntaxError as exc:
		raise ValueError(f"hooks condition syntax is invalid: {condition}") from exc
	for node in ast.walk(tree):
		if isinstance(node, ast.Call) and (
			node.keywords or not isinstance(node.func, ast.Attribute) or node.func.attr not in _ALLOWED_METHODS
		):
			raise ValueError(f"hooks condition uses unsupported call: {condition}")
	return tree

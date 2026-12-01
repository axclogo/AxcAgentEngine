"""Protect explicit tool receipts across message transformations. 保护显式工具回执不被消息转换丢弃。"""

import json

from axc_agent_engine.extensions.execution import ExecutionContext

PERSISTENT_TOOL_RESULTS_PREFIX = "[Persistent tool results]\n"


def remember_receipts(ctx: ExecutionContext, name: str, records: dict) -> None:
	for key, value in records.items():
		payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
		ctx.runtime.required_tool_context[key] = f"{name}: {payload}"


def receipt_message(ctx: ExecutionContext) -> dict | None:
	if not ctx.runtime.required_tool_context:
		return None
	records = []
	for entry in ctx.runtime.required_tool_context.values():
		name, payload = entry.split(": ", 1)
		records.append({"tool": name, "value": json.loads(payload)})
	content = json.dumps(
		{"records": records}, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
	)
	return {"role": "system", "content": PERSISTENT_TOOL_RESULTS_PREFIX + content}


def assert_receipts(ctx: ExecutionContext, messages: list[dict]) -> None:
	from axc_agent_engine.extensions.execution_hooks import current_execution_hooks

	protected = protected_receipt_message(ctx)
	if protected is not None and protected in messages:
		return
	for original in ctx.runtime.required_tool_context.values():
		if not _has_tool_receipt(original, messages):
			raise current_execution_hooks().context_error("A plugin removed or changed required tool context")


def carry_receipts(ctx: ExecutionContext, messages: list[dict]) -> list[dict]:
	if not ctx.runtime.required_tool_context:
		for message in messages:
			if message.get("context_records"):
				remember_receipts(ctx, message["name"], message["context_records"])
	protected = protected_receipt_message(ctx)
	missing = any(not _has_tool_receipt(entry, messages) for entry in ctx.runtime.required_tool_context.values())
	if missing and protected is not None and protected not in messages:
		return [protected, *messages]
	return messages


def _has_tool_receipt(original: str, messages: list[dict]) -> bool:
	name, payload = original.split(": ", 1)
	return any(m.get("role") == "tool" and m.get("name") == name and payload in m.get("content", "") for m in messages)


def protected_receipt_message(ctx: ExecutionContext) -> dict | None:
	from axc_agent_engine.extensions.execution_hooks import current_execution_hooks

	custom = current_execution_hooks().receipt_message(ctx)
	return custom if custom is not None else receipt_message(ctx)

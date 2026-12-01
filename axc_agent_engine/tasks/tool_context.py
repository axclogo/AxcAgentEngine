"""Lossless tool observations, separate from model summaries. 无损工具观测独立于模型摘要。"""

import json

from axc_agent_engine.core.context import ExecutionContext
from axc_agent_engine.tasks.binding import current_binding
from axc_agent_engine.tasks.context import TASK_PROMPT_PREFIX
from axc_agent_engine.tasks.context_encoding import decode_context, encode_context
from axc_agent_engine.tasks.errors import TaskError, TaskErrorCode
from axc_agent_engine.tasks.schema import canonical_json

PERSISTENT_TOOL_RESULTS_PREFIX = "[Persistent tool results]\n"


def remember_tool_context(ctx: ExecutionContext, name: str, records: dict[str, dict]) -> None:
	"""Only explicit resource keys supersede older observations. 仅显式资源键可替换旧观测。"""
	for key, value in records.items():
		ctx.runtime.required_tool_context[key] = f"{name}: {canonical_json(value)}"


def tool_context_message(ctx: ExecutionContext) -> dict | None:
	if not ctx.runtime.required_tool_context:
		return None
	return {"role": "system", "content": PERSISTENT_TOOL_RESULTS_PREFIX + canonical_json(_encoded_context(ctx))}


def _encoded_context(ctx: ExecutionContext) -> dict:
	binding = current_binding()
	prompt = binding.required_prompt if binding is not None else ctx.runtime.required_task_context
	documents = {}
	if prompt.startswith(TASK_PROMPT_PREFIX):
		documents["task_context"] = decode_context(json.loads(prompt[len(TASK_PROMPT_PREFIX) :]))
	entries = []
	for entry in ctx.runtime.required_tool_context.values():
		name, payload = entry.split(": ", 1)
		entries.append({"tool": name, "value": json.loads(payload)})
	return encode_context({"records": entries}, documents)


def assert_tool_context(ctx: ExecutionContext, messages: list[dict]) -> None:
	"""Check the actual provider request after all hooks. 在所有钩子之后核对实际供应方请求。"""
	protected = tool_context_message(ctx)
	carried = protected is not None and protected in messages
	for original in ctx.runtime.required_tool_context.values():
		name, payload = original.split(": ", 1)
		if not carried and not any(
			(m.get("role") == "tool" and m.get("name") == name and payload in m.get("content", "")) for m in messages
		):
			raise TaskError(TaskErrorCode.INVALID_CONTRACT, "A plugin removed or changed required tool context")
	if binding := current_binding():
		data = binding.required_prompt + (protected["content"] if protected else "")
		if len(data.encode("utf-8")) > binding.contract.policy.required_input_bytes:
			raise TaskError(
				TaskErrorCode.REQUIRED_INPUT_OVERFLOW, "Required tool context exceeds its UTF-8 byte budget"
			)


def carry_tool_context(ctx: ExecutionContext, messages: list[dict]) -> list[dict]:
	"""Assemble protocol receipts before plugins; never repair their removal. 插件前组装协议回执，之后不修补删除。"""
	for entry in ctx.runtime.required_tool_context.values():
		name, payload = entry.split(": ", 1)
		if not any(
			m.get("role") == "tool" and m.get("name") == name and payload in m.get("content", "") for m in messages
		):
			protected = tool_context_message(ctx)
			assert protected is not None
			return [protected, *messages]
	return messages

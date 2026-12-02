"""Lossless tool observations, separate from model summaries. 无损工具观测独立于模型摘要。"""

import json

from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.plugin_support.receipts import PERSISTENT_TOOL_RESULTS_PREFIX
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import current_binding
from axc_agent_engine.plugins.runtime.task_runtime.domain.context import TASK_PROMPT_PREFIX
from axc_agent_engine.plugins.runtime.task_runtime.domain.context_encoding import decode_context, encode_context
from axc_agent_engine.plugins.runtime.task_runtime.errors import InvalidTaskError, TaskErrorCode
from axc_agent_engine.plugins.runtime.task_runtime.schema import canonical_json


def tool_context_message(ctx: ExecutionContext) -> dict | None:
	if not ctx.runtime.required_tool_context:
		return None
	if current_binding() is None and not ctx.runtime.extension_state.get("tasks.required_prompt"):
		from axc_agent_engine.plugin_support.receipts import receipt_message

		return receipt_message(ctx)
	return {"role": "system", "content": PERSISTENT_TOOL_RESULTS_PREFIX + canonical_json(_encoded_context(ctx))}


def _encoded_context(ctx: ExecutionContext) -> dict:
	binding = current_binding()
	prompt = (
		binding.required_prompt if binding is not None else ctx.runtime.extension_state.get("tasks.required_prompt", "")
	)
	documents = {}
	if prompt.startswith(TASK_PROMPT_PREFIX):
		documents["task_context"] = decode_context(json.loads(prompt[len(TASK_PROMPT_PREFIX) :]))
	entries = []
	for entry in ctx.runtime.required_tool_context.values():
		name, payload = entry.split(": ", 1)
		entries.append({"tool": name, "value": json.loads(payload)})
	return encode_context({"records": entries}, documents)


def assert_task_receipt_budget(ctx: ExecutionContext) -> None:
	"""Validate the task's complete mandatory input budget. 校验任务全部必需输入的预算。"""
	if binding := current_binding():
		protected = tool_context_message(ctx)
		data = binding.required_prompt + (protected["content"] if protected else "")
		if len(data.encode("utf-8")) > binding.contract.policy.required_input_bytes:
			raise InvalidTaskError(
				TaskErrorCode.REQUIRED_INPUT_OVERFLOW, "Required tool context exceeds its UTF-8 byte budget"
			)

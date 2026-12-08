"""Runtime objects for tool orchestration. 工具编排使用的运行时对象。"""

from __future__ import annotations

import asyncio
import uuid
from copy import deepcopy
from dataclasses import replace

from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.runtime_ports import ToolRegistryPort
from axc_agent_engine.extensions.tool_call import FilePreviewError, ToolCallRuntime
from axc_agent_engine.extensions.tool_context import ToolContext


def step_timeout(ctx: ExecutionContext) -> float:
	timeout = ctx.config.step_timeout
	return float(timeout) if timeout and timeout > 0 else 0.0


def tool_runtime(tc: dict, ctx: ExecutionContext, registry: ToolRegistryPort) -> ToolCallRuntime:
	name = tc.get("name", "")
	return ToolCallRuntime(
		name=name,
		arguments=tc.get("arguments", {}),
		tool_call_id=tc.get("id") or uuid.uuid4().hex,
		actor=ctx.state.metadata.get("actor", ctx.state.metadata.get("agent_name", "")),
		session_id=ctx.state.metadata.get("session_id", ""),
		tool_def=registry.get(name),
		argument_error=tc.get("argument_error", ""),
		initiator=ctx.state.metadata.get("invocation_initiator", "agent"),
		explanation=tc.get("explanation", ""),
	)


def push_current_tool_runtime(ctx: ExecutionContext, runtime: ToolCallRuntime) -> int:
	"""Store per-task tool metadata so observability plugins can correlate hooks safely. 按任务保存工具元数据，供观测插件关联钩子。"""
	task = asyncio.current_task()
	key = id(task) if task else id(runtime)
	contexts = ctx.runtime.plugin_states.setdefault("_tool_runtime_contexts", {})
	contexts[key] = {
		"previous": contexts.get(key),
		"runtime": runtime,
		"tool_name": runtime.name,
		"tool_call_id": runtime.tool_call_id,
		"actor": runtime.actor,
		"session_id": runtime.session_id,
		"initiator": runtime.initiator,
		"capability": runtime.tool_def.capability if runtime.tool_def else "",
		"risk_level": runtime.effective_risk_level,
		"is_read_only": runtime.tool_def.is_read_only if runtime.tool_def else False,
	}
	return key


def pop_current_tool_runtime(ctx: ExecutionContext, key: int) -> None:
	contexts = ctx.runtime.plugin_states.get("_tool_runtime_contexts")
	if isinstance(contexts, dict):
		metadata = contexts.pop(key, None)
		if metadata is not None and metadata.get("previous") is not None:
			contexts[key] = metadata["previous"]


def tool_context(ctx: ExecutionContext, runtime: ToolCallRuntime) -> ToolContext:
	return ToolContext(
		approval=runtime.approval,
		approved_file_changes=runtime.approved_file_changes,
		workspace=ctx.config.workspace,
		exec_ctx=ctx,
		session_id=ctx.state.metadata.get("session_id", ""),
		agent_name=ctx.state.metadata.get("agent_name", ""),
		tool_name=runtime.name,
		tool_call_id=runtime.tool_call_id,
		interaction_channel=ctx.runtime.interaction_channel,
		initiator=runtime.initiator,
	)


async def preview_file_changes(ctx: ExecutionContext, arguments: dict) -> list[dict]:
	from axc_agent_engine.plugins.runtime.tool_runtime.tools.validation import ToolArgumentValidator

	metadata = ctx.runtime.plugin_states.get("_tool_runtime_contexts", {}).get(id(asyncio.current_task()), {})
	runtime = metadata.get("runtime")
	if runtime is None:
		raise FilePreviewError("Tool approval requires an active invocation")
	if runtime.tool_def is None:
		raise FilePreviewError(f"Unknown tool: {runtime.name}")
	if runtime.tool_def.preview is None:
		return []
	from axc_agent_engine.plugins.runtime.tool_runtime.tools.policy import evaluate_tool_policy

	policy = evaluate_tool_policy(ctx, replace(runtime, arguments=arguments))
	if not policy.allowed:
		raise FilePreviewError(policy.to_error().message)
	if error := ToolArgumentValidator().validate(runtime.tool_def, arguments):
		raise FilePreviewError(error)
	result = await runtime.tool_def.preview(arguments, tool_context(ctx, runtime).to_dict())
	if result.is_error:
		raise FilePreviewError(str(result.content))
	changes = result.metadata["file_changes"]
	runtime.approved_file_changes = deepcopy(changes)
	runtime.approved_arguments = deepcopy(arguments)
	return deepcopy(changes)

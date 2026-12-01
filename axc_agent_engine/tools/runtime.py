"""Runtime objects for tool orchestration. 工具编排使用的运行时对象。"""

from __future__ import annotations

import asyncio
import uuid
from copy import deepcopy
from dataclasses import dataclass, field, replace

from axc_agent_engine.core.context import ExecutionContext
from axc_agent_engine.core.schema import ToolDefinition
from axc_agent_engine.tasks.contracts import ReconciliationApproval
from axc_agent_engine.tools.context import ToolContext
from axc_agent_engine.tools.registry import ToolRegistry


@dataclass
class ToolCallRuntime:
	"""Runtime context for one tool call. 单次工具调用的运行时上下文。"""

	name: str
	arguments: dict
	tool_call_id: str
	actor: str
	session_id: str
	tool_def: ToolDefinition | None = None
	argument_error: str = ""
	reconciliation_approval: ReconciliationApproval = field(
		default_factory=lambda: ReconciliationApproval(status="not_required")
	)
	approved_file_changes: list[dict] | None = None
	approved_arguments: dict | None = None
	reconciliation_preview: dict | None = None


def step_timeout(ctx: ExecutionContext) -> float:
	timeout = ctx.config.step_timeout
	return float(timeout) if timeout and timeout > 0 else 0.0


def tool_runtime(tc: dict, ctx: ExecutionContext, registry: ToolRegistry) -> ToolCallRuntime:
	name = tc.get("name", "")
	return ToolCallRuntime(
		name=name,
		arguments=tc.get("arguments", {}),
		tool_call_id=tc.get("id") or uuid.uuid4().hex,
		actor=ctx.state.metadata.get("agent_name", ""),
		session_id=ctx.state.metadata.get("session_id", ""),
		tool_def=registry.get(name),
		argument_error=tc.get("argument_error", ""),
	)


def push_current_tool_runtime(ctx: ExecutionContext, runtime: ToolCallRuntime) -> int:
	"""Store per-task tool metadata so observability plugins can correlate hooks safely. 按任务保存工具元数据，供观测插件关联钩子。"""
	task = asyncio.current_task()
	key = id(task) if task else id(runtime)
	contexts = ctx.runtime.plugin_states.setdefault("_tool_runtime_contexts", {})
	contexts[key] = {
		"runtime": runtime,
		"tool_name": runtime.name,
		"tool_call_id": runtime.tool_call_id,
		"actor": runtime.actor,
		"session_id": runtime.session_id,
		"capability": runtime.tool_def.capability if runtime.tool_def else "",
		"risk_level": runtime.tool_def.risk_level if runtime.tool_def else "",
		"is_read_only": runtime.tool_def.is_read_only if runtime.tool_def else False,
	}
	return key


def pop_current_tool_runtime(ctx: ExecutionContext, key: int) -> None:
	contexts = ctx.runtime.plugin_states.get("_tool_runtime_contexts")
	if isinstance(contexts, dict):
		contexts.pop(key, None)


def tool_context(ctx: ExecutionContext, runtime: ToolCallRuntime) -> ToolContext:
	return ToolContext(
		reconciliation_approval=runtime.reconciliation_approval,
		approved_file_changes=runtime.approved_file_changes,
		workspace=ctx.config.workspace,
		exec_ctx=ctx,
		session_id=ctx.state.metadata.get("session_id", ""),
		agent_name=ctx.state.metadata.get("agent_name", ""),
		tool_name=runtime.name,
		tool_call_id=runtime.tool_call_id,
		interaction_channel=ctx.runtime.interaction_channel,
	)


class FilePreviewError(ValueError):
	"""A dry run failed before requesting approval. 审批请求前试运行失败。"""


async def preview_file_changes(ctx: ExecutionContext, arguments: dict) -> list[dict]:
	from axc_agent_engine.tools.executor import ToolArgumentValidator

	metadata = ctx.runtime.plugin_states.get("_tool_runtime_contexts", {}).get(id(asyncio.current_task()), {})
	runtime = metadata.get("runtime")
	if runtime is None:
		raise FilePreviewError("Tool approval requires an active invocation")
	if runtime.tool_def is None:
		raise FilePreviewError(f"Unknown tool: {runtime.name}")
	if runtime.tool_def.preview is None:
		return []
	from axc_agent_engine.tools.policy import evaluate_tool_policy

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

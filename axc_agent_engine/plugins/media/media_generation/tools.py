"""Typed Agent tools with explicit mutation semantics. 带明确变更语义的类型化 Agent 工具。"""

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_output import ToolOutput

from .contracts import GenerationBatchPort, GenerationPort, GenerationRequest


class JobRequest(BaseModel):
	model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
	job_id: str


class BatchRequest(BaseModel):
	model_config = ConfigDict(extra="forbid")
	batch_id: str


DECLARATIONS = tuple(
	ToolDeclaration(
		name,
		title,
		description=description,
		capability=f"media_generation_{'read' if read else 'write'}",
		risk_level="safe" if read else "moderate",
		produces_file_changes=not read,
	)
	for name, title, description, read in (
		("media_generation_read", "Read", "读取宿主已授权的生成作业与费用回执", True),
		("media_generation_submit", "Submit", "提交宿主已授权的作业；未知结果不能再次提交，应先核对", False),
		("media_generation_refresh", "Refresh", "查询供应商回执并保存进度，不重复提交生成请求", False),
		("media_generation_cancel", "Cancel", "请求取消，外部效果未核实时保留待确认状态", False),
		(
			"media_generation_inspect",
			"核对生成回执",
			"只读查询供应商真实回执，不修改作业；无回执仍表示未知，不能据此重新生成",
			True,
		),
		(
			"media_generation_propose",
			"Quote generation",
			"按精确模型、操作、素材和参数获取报价，不授权或发起收费生成",
			True,
		),
		("media_generation_batch_read", "Read generation batch", "读取已授权批次的固定作业编号及累计费用", True),
		(
			"media_generation_batch_advance",
			"Advance generation batch",
			"有限推进已授权批次，未知结果只核对原作业",
			False,
		),
		(
			"media_generation_batch_cancel",
			"Cancel generation batch",
			"请求取消批次，保留真实费用与结果未知的预留",
			False,
		),
	)
)
CAPABILITIES = (
	CapabilityDeclaration("media_generation_write", "moderate"),
	CapabilityDeclaration("media_generation_read", "safe"),
)


def _handler(operation, model, argument, synchronous):
	async def execute(arguments, context):
		request = model.model_validate(arguments)
		value = getattr(request, argument) if argument is not None else request
		result = operation(value) if synchronous else await operation(value)
		content = (
			result.model_dump(mode="json")
			if isinstance(result, BaseModel)
			else [item.model_dump(mode="json") for item in result]
		)
		return ToolOutput(content=content, content_type="json")

	return execute


def tools(jobs: GenerationPort, batches: GenerationBatchPort):
	bindings: tuple[tuple[Callable[..., Any], type[BaseModel], str | None, bool], ...] = (
		(jobs.read, JobRequest, "job_id", True),
		(jobs.submit, JobRequest, "job_id", False),
		(jobs.refresh, JobRequest, "job_id", False),
		(jobs.cancel, JobRequest, "job_id", False),
		(jobs.inspect, JobRequest, "job_id", False),
		(batches.propose, GenerationRequest, None, False),
		(batches.read_batch, BatchRequest, "batch_id", True),
		(batches.advance_batch, BatchRequest, "batch_id", False),
		(batches.cancel_batch, BatchRequest, "batch_id", False),
	)
	return [
		ToolDefinition(
			name=declaration.name,
			display_name=declaration.display_name,
			description=declaration.description,
			parameters=model.model_json_schema(),
			execute=_handler(operation, model, argument, synchronous),
			is_read_only=declaration.risk_level == "safe",
			capability=declaration.capability,
			risk_level=declaration.risk_level,
			timeout=360,
		)
		for declaration, (operation, model, argument, synchronous) in zip(DECLARATIONS, bindings, strict=True)
	]

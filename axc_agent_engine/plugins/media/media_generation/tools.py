"""Typed Agent tools with explicit mutation semantics. 带明确变更语义的类型化 Agent 工具。"""

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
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
		title_en,
		description=description,
		capability=f"media_generation_{'read' if read else 'write'}",
		risk_level="safe" if read else "moderate",
		parameters=model.model_json_schema(),
		invocation="agent",
		availability=None,
		produces_file_changes=not read,
	)
	for name, title, title_en, description, read, model in (
		(
			"media_generation_read",
			"读取生成作业",
			"Read generation job",
			"Read a host-authorized generation job and its cost receipt.",
			True,
			JobRequest,
		),
		(
			"media_generation_submit",
			"提交生成作业",
			"Submit generation job",
			"Submit an authorized job; reconcile unknown results before resubmitting.",
			False,
			JobRequest,
		),
		(
			"media_generation_refresh",
			"刷新生成作业",
			"Refresh generation job",
			"Query and persist provider progress without resubmitting generation.",
			False,
			JobRequest,
		),
		(
			"media_generation_cancel",
			"取消生成作业",
			"Cancel generation job",
			"Request cancellation and retain pending state while external effects are unknown.",
			False,
			JobRequest,
		),
		(
			"media_generation_inspect",
			"核对生成回执",
			"Inspect generation receipt",
			"Read the real provider receipt without modifying the job or inferring completion.",
			True,
			JobRequest,
		),
		(
			"media_generation_propose",
			"生成报价",
			"Quote generation",
			"Quote the exact model, operation, assets and parameters without authorizing charges.",
			True,
			GenerationRequest,
		),
		(
			"media_generation_batch_read",
			"读取生成批次",
			"Read generation batch",
			"Read fixed job IDs and accumulated costs for an authorized batch.",
			True,
			BatchRequest,
		),
		(
			"media_generation_batch_advance",
			"推进生成批次",
			"Advance generation batch",
			"Advance an authorized batch once, reconciling only original jobs.",
			False,
			BatchRequest,
		),
		(
			"media_generation_batch_cancel",
			"取消生成批次",
			"Cancel generation batch",
			"Cancel a batch while retaining real costs and unknown-result reservations.",
			False,
			BatchRequest,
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
		ToolDefinition.from_declaration(
			declaration,
			ToolExecution(
				execute=_handler(operation, model, argument, synchronous),
				is_read_only=declaration.risk_level == "safe",
				timeout=360,
			),
		)
		for declaration, (operation, model, argument, synchronous) in zip(DECLARATIONS, bindings, strict=True)
	]

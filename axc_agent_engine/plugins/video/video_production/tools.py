"""Typed Agent tools with explicit mutation semantics. 带明确变更语义的类型化 Agent 工具。"""

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput

from .contracts import ProductionSpec


class PrepareRequest(BaseModel):
	model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
	spec: ProductionSpec


class ReadRequest(BaseModel):
	model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
	production_id: str


class AdvanceRequest(BaseModel):
	model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
	production_id: str


class CancelRequest(BaseModel):
	model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
	production_id: str


DECLARATIONS = (
	ToolDeclaration(
		"video_production_prepare",
		"准备制作",
		"Prepare production",
		"video_production_write",
		"moderate",
		description="Pin project and authorized shot jobs, then create a production record.",
		parameters=PrepareRequest.model_json_schema(),
		invocation="agent",
		availability=None,
		produces_file_changes=True,
	),
	ToolDeclaration(
		"video_production_read",
		"读取制作",
		"Read production",
		"video_production_read",
		description="Read production progress and review evidence; ready does not mean accepted.",
		parameters=ReadRequest.model_json_schema(),
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"video_production_advance",
		"推进制作",
		"Advance production",
		"video_production_write",
		"moderate",
		description="Advance generation, rendering and review once without busy polling or paid retries.",
		parameters=AdvanceRequest.model_json_schema(),
		invocation="agent",
		availability=None,
		produces_file_changes=True,
	),
	ToolDeclaration(
		"video_production_cancel",
		"取消制作",
		"Cancel production",
		"video_production_write",
		"moderate",
		description="Cancel production and reconcile generation cancellation while retaining existing outputs.",
		parameters=CancelRequest.model_json_schema(),
		invocation="agent",
		availability=None,
		produces_file_changes=True,
	),
)
CAPABILITIES = (
	CapabilityDeclaration("video_production_write", "moderate"),
	CapabilityDeclaration("video_production_read", "safe"),
)


def tools(service):
	async def prepare(arguments, context):
		request = PrepareRequest.model_validate(arguments)
		return ToolOutput(content=service.prepare(request.spec).model_dump(mode="json"), content_type="json")

	async def read(arguments, context):
		request = ReadRequest.model_validate(arguments)
		return ToolOutput(content=service.read(request.production_id).model_dump(mode="json"), content_type="json")

	async def advance(arguments, context):
		request = AdvanceRequest.model_validate(arguments)
		return ToolOutput(
			content=(await service.advance(request.production_id)).model_dump(mode="json"), content_type="json"
		)

	async def cancel(arguments, context):
		request = CancelRequest.model_validate(arguments)
		return ToolOutput(
			content=(await service.cancel(request.production_id)).model_dump(mode="json"), content_type="json"
		)

	bindings: tuple[tuple[Callable[..., Any], type[BaseModel], bool], ...] = (
		(prepare, PrepareRequest, False),
		(read, ReadRequest, True),
		(advance, AdvanceRequest, False),
		(cancel, CancelRequest, False),
	)
	return [
		ToolDefinition.from_declaration(declaration, ToolExecution(execute=execute, is_read_only=read, timeout=360))
		for declaration, (execute, _, read) in zip(DECLARATIONS, bindings, strict=True)
	]

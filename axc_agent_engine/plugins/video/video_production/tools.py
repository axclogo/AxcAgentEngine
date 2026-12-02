"""Typed Agent tools with explicit mutation semantics. 带明确变更语义的类型化 Agent 工具。"""

from pydantic import BaseModel, ConfigDict

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition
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
		"Prepare",
		capability="video_production_write",
		risk_level="moderate",
		description="固定项目版本及已授权分镜作业，创建制作记录",
		produces_file_changes=True,
	),
	ToolDeclaration(
		"video_production_read",
		"Read",
		capability="video_production_read",
		risk_level="safe",
		description="读取制作进度及审查证据，ready 不代表任务已验收",
		produces_file_changes=False,
	),
	ToolDeclaration(
		"video_production_advance",
		"Advance",
		capability="video_production_write",
		risk_level="moderate",
		description="有限推进生成、渲染和审查，不忙轮询或自动重试付费生成",
		produces_file_changes=True,
	),
	ToolDeclaration(
		"video_production_cancel",
		"Cancel",
		capability="video_production_write",
		risk_level="moderate",
		description="取消制作并核对生成作业取消回执，保留既有产物",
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
		result = service.prepare(request.spec)
		payload = result.model_dump(mode="json") if isinstance(result, BaseModel) else list(result)
		return ToolOutput(content=payload, content_type="json")

	async def read(arguments, context):
		request = ReadRequest.model_validate(arguments)
		result = service.read(request.production_id)
		payload = result.model_dump(mode="json") if isinstance(result, BaseModel) else list(result)
		return ToolOutput(content=payload, content_type="json")

	async def advance(arguments, context):
		request = AdvanceRequest.model_validate(arguments)
		result = await service.advance(request.production_id)
		payload = result.model_dump(mode="json") if isinstance(result, BaseModel) else list(result)
		return ToolOutput(content=payload, content_type="json")

	async def cancel(arguments, context):
		request = CancelRequest.model_validate(arguments)
		result = await service.cancel(request.production_id)
		payload = result.model_dump(mode="json") if isinstance(result, BaseModel) else list(result)
		return ToolOutput(content=payload, content_type="json")

	bindings = (
		(prepare, PrepareRequest, False),
		(read, ReadRequest, True),
		(advance, AdvanceRequest, False),
		(cancel, CancelRequest, False),
	)
	return [
		ToolDefinition(
			name=declaration.name,
			display_name=declaration.display_name,
			description=declaration.description,
			parameters=request.model_json_schema(),
			execute=execute,
			is_read_only=read,
			capability=declaration.capability,
			risk_level=declaration.risk_level,
			timeout=360,
		)
		for declaration, (execute, request, read) in zip(DECLARATIONS, bindings, strict=True)
	]

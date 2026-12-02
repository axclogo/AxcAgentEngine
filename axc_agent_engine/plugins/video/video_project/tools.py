"""Typed Agent tools with explicit mutation semantics. 带明确变更语义的类型化 Agent 工具。"""

from pydantic import BaseModel, ConfigDict

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_output import ToolOutput

from .contracts import Project
from .storyboard_tools import DECLARATION as STORYBOARD_DECLARATION
from .storyboard_tools import tool as storyboard_tool


class ReadRequest(BaseModel):
	model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
	project_id: str
	revision: int | None = None


class SaveRequest(BaseModel):
	model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
	project: Project
	expected_revision: int


class HistoryRequest(BaseModel):
	model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
	project_id: str


class RestoreRequest(BaseModel):
	model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
	project_id: str
	revision: int
	expected_revision: int


DECLARATIONS = (
	ToolDeclaration(
		"video_project_read",
		"Read",
		capability="video_project_read",
		risk_level="safe",
		description="读取固定版本或最新项目版本",
		produces_file_changes=False,
	),
	ToolDeclaration(
		"video_project_save",
		"Save",
		capability="video_project_write",
		risk_level="moderate",
		description="保存完整项目并校验预期版本，版本 0 表示新建",
		produces_file_changes=True,
	),
	ToolDeclaration(
		"video_project_history",
		"History",
		capability="video_project_read",
		risk_level="safe",
		description="列出保留的项目版本号",
		produces_file_changes=False,
	),
	ToolDeclaration(
		"video_project_restore",
		"Restore",
		capability="video_project_write",
		risk_level="moderate",
		description="从历史版本追加新版本，不覆盖历史",
		produces_file_changes=True,
	),
) + (STORYBOARD_DECLARATION,)
CAPABILITIES = (
	CapabilityDeclaration("video_project_write", "moderate"),
	CapabilityDeclaration("video_project_read", "safe"),
)


def tools(service):
	async def read(arguments, context):
		request = ReadRequest.model_validate(arguments)
		result = service.read(request.project_id, request.revision)
		payload = result.model_dump(mode="json") if isinstance(result, BaseModel) else list(result)
		return ToolOutput(content=payload, content_type="json")

	async def save(arguments, context):
		request = SaveRequest.model_validate(arguments)
		result = service.save(request.project, request.expected_revision)
		payload = result.model_dump(mode="json") if isinstance(result, BaseModel) else list(result)
		return ToolOutput(content=payload, content_type="json")

	async def history(arguments, context):
		request = HistoryRequest.model_validate(arguments)
		result = service.history(request.project_id)
		payload = result.model_dump(mode="json") if isinstance(result, BaseModel) else list(result)
		return ToolOutput(content=payload, content_type="json")

	async def restore(arguments, context):
		request = RestoreRequest.model_validate(arguments)
		result = service.restore(request.project_id, request.revision, request.expected_revision)
		payload = result.model_dump(mode="json") if isinstance(result, BaseModel) else list(result)
		return ToolOutput(content=payload, content_type="json")

	bindings = (
		(read, ReadRequest, True),
		(save, SaveRequest, False),
		(history, HistoryRequest, True),
		(restore, RestoreRequest, False),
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
		for declaration, (execute, request, read) in zip(DECLARATIONS[:4], bindings, strict=True)
	] + [storyboard_tool(service)]

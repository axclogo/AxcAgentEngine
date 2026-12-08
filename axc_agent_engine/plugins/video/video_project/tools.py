"""Typed Agent tools with explicit mutation semantics. 带明确变更语义的类型化 Agent 工具。"""

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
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
		"读取项目",
		"Read project",
		"video_project_read",
		description="Read a fixed or latest project revision.",
		parameters=ReadRequest.model_json_schema(),
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"video_project_save",
		"保存项目",
		"Save project",
		"video_project_write",
		"moderate",
		description="Save a complete project at an expected revision; revision zero creates a project.",
		parameters=SaveRequest.model_json_schema(),
		invocation="agent",
		availability=None,
		produces_file_changes=True,
	),
	ToolDeclaration(
		"video_project_history",
		"项目历史",
		"Project history",
		"video_project_read",
		description="List retained project revision numbers.",
		parameters=HistoryRequest.model_json_schema(),
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"video_project_restore",
		"恢复项目",
		"Restore project",
		"video_project_write",
		"moderate",
		description="Append a new revision from history without overwriting prior revisions.",
		parameters=RestoreRequest.model_json_schema(),
		invocation="agent",
		availability=None,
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
		return ToolOutput(content=result.model_dump(mode="json"), content_type="json")

	async def save(arguments, context):
		request = SaveRequest.model_validate(arguments)
		result = service.save(request.project, request.expected_revision)
		return ToolOutput(content=result.model_dump(mode="json"), content_type="json")

	async def history(arguments, context):
		request = HistoryRequest.model_validate(arguments)
		return ToolOutput(content=list(service.history(request.project_id)), content_type="json")

	async def restore(arguments, context):
		request = RestoreRequest.model_validate(arguments)
		result = service.restore(request.project_id, request.revision, request.expected_revision)
		return ToolOutput(content=result.model_dump(mode="json"), content_type="json")

	bindings: tuple[tuple[Callable[..., Any], type[BaseModel], bool], ...] = (
		(read, ReadRequest, True),
		(save, SaveRequest, False),
		(history, HistoryRequest, True),
		(restore, RestoreRequest, False),
	)
	return [
		ToolDefinition.from_declaration(declaration, ToolExecution(execute=execute, is_read_only=read, timeout=360))
		for declaration, (execute, _, read) in zip(DECLARATIONS[:4], bindings, strict=True)
	] + [storyboard_tool(service)]

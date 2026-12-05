"""Editor-neutral schemas and Agent command tools. 编辑器无关的协议结构与 Agent 命令工具。"""

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, Field

from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.video.video_project.contracts import Document, EditCommand, editing_protocol


class StateRequest(Document):
	project_id: str = Field(min_length=1)


class HistoryRequest(StateRequest):
	after_revision: int = Field(default=0, ge=0, strict=True)
	limit: int = Field(default=100, ge=1, le=1000, strict=True)


DECLARATIONS = tuple(
	ToolDeclaration(
		name,
		label,
		capability="video_project_read" if read else "video_project_write",
		risk_level="safe" if read else "moderate",
		description=description,
		produces_file_changes=not read,
	)
	for name, label, description, read in (
		("video_editing_protocol", "Protocol", "读取编辑协议、JSON Schema、时间单位和撤销策略", True),
		("video_editing_state", "Editing state", "读取最新项目版本及共享撤销/重做目标", True),
		("video_editing_history", "Editing history", "按项目版本分页读取已提交编辑回执", True),
		("video_editing_apply", "Edit", "原子提交 JSON Patch、撤销或重做；须携带命令 ID 和预期版本", False),
	)
)


def tools(service):
	async def protocol(arguments, context):
		Document.model_validate(arguments)
		return ToolOutput(content=editing_protocol(), content_type="json")

	async def state(arguments, context):
		request = StateRequest.model_validate(arguments)
		return ToolOutput(content=service.edit_state(request.project_id).model_dump(mode="json"), content_type="json")

	async def history(arguments, context):
		request = HistoryRequest.model_validate(arguments)
		results = service.edit_history(request.project_id, request.after_revision, request.limit)
		return ToolOutput(content=[item.model_dump(mode="json") for item in results], content_type="json")

	async def apply(arguments, context):
		result = service.edit(EditCommand.model_validate(arguments))
		return ToolOutput(content=result.model_dump(mode="json"), content_type="json")

	bindings: tuple[tuple[Callable[..., Any], type[BaseModel]], ...] = (
		(protocol, Document),
		(state, StateRequest),
		(history, HistoryRequest),
		(apply, EditCommand),
	)
	return [
		ToolDefinition(
			name=declaration.name,
			display_name=declaration.display_name,
			description=declaration.description,
			parameters=request.model_json_schema(),
			execute=execute,
			is_read_only=declaration.risk_level == "safe",
			capability=declaration.capability,
			risk_level=declaration.risk_level,
		)
		for declaration, (execute, request) in zip(DECLARATIONS, bindings, strict=True)
	]

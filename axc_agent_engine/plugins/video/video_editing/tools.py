"""Editor-neutral schemas and Agent command tools. 编辑器无关的协议结构与 Agent 命令工具。"""

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, Field

from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.video.video_project.contracts import Document, EditCommand, editing_protocol


class StateRequest(Document):
	project_id: str = Field(min_length=1)


class HistoryRequest(StateRequest):
	after_revision: int = Field(default=0, ge=0, strict=True)
	limit: int = Field(default=100, ge=1, le=1000, strict=True)


DECLARATIONS = (
	ToolDeclaration(
		"video_editing_protocol",
		"编辑协议",
		"Editing protocol",
		"video_project_read",
		description="Read the editing protocol, JSON Schema, time units and undo policy.",
		parameters=Document.model_json_schema(),
		invocation="standalone",
		availability=None,
	),
	ToolDeclaration(
		"video_editing_state",
		"编辑状态",
		"Editing state",
		"video_project_read",
		description="Read the latest project revision and shared undo/redo targets.",
		parameters=StateRequest.model_json_schema(),
		invocation="standalone",
		availability=None,
	),
	ToolDeclaration(
		"video_editing_history",
		"编辑历史",
		"Editing history",
		"video_project_read",
		description="Read committed editing receipts paginated by project revision.",
		parameters=HistoryRequest.model_json_schema(),
		invocation="standalone",
		availability=None,
	),
	ToolDeclaration(
		"video_editing_apply",
		"应用编辑",
		"Apply edit",
		"video_project_write",
		"moderate",
		description="Atomically submit a JSON Patch, undo or redo with a command ID and expected revision.",
		parameters=EditCommand.model_json_schema(),
		invocation="standalone",
		availability=None,
		produces_file_changes=True,
	),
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
		ToolDefinition.from_declaration(
			declaration,
			ToolExecution(execute=execute, is_read_only=declaration.risk_level == "safe"),
		)
		for declaration, (execute, _) in zip(DECLARATIONS, bindings, strict=True)
	]

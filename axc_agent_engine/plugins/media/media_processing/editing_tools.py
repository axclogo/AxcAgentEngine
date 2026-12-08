"""Editing and interchange tools without additional engine services. 无额外引擎服务的编辑及交换工具。"""

from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput

from .contracts import RenderSpec, Timeline
from .fcpxml import export_fcpxml
from .subtitles import format_captions, parse_captions, resegment_captions
from .timeline_edit import TimelineEdit, apply_timeline_edit


class EditRequest(BaseModel):
	model_config = ConfigDict(extra="forbid")
	timeline: Timeline
	edits: tuple[TimelineEdit, ...] = Field(min_length=1)


class CaptionRequest(BaseModel):
	model_config = ConfigDict(extra="forbid")
	content: str
	input_format: Literal["srt", "vtt", "json"] = "srt"
	output_format: Literal["srt", "vtt", "json"] = "srt"
	max_chars: int | None = Field(default=None, ge=1)


class ExportRequest(BaseModel):
	model_config = ConfigDict(extra="forbid")
	spec: RenderSpec
	title: str = "Video project"


DECLARATIONS = tuple(
	ToolDeclaration(
		name,
		title,
		title_en,
		"media_processing_read",
		description=description,
		parameters=model.model_json_schema(),
		invocation="agent",
		availability=None,
	)
	for name, title, title_en, description, model in (
		(
			"media_timeline_edit",
			"编辑时间线",
			"Edit timeline",
			"Split, trim, move and ripple-edit tracks, returning a document to save.",
			EditRequest,
		),
		(
			"media_captions_convert",
			"转换字幕",
			"Convert captions",
			"Import or export SRT, VTT or JSON captions with optional resegmentation.",
			CaptionRequest,
		),
		(
			"media_timeline_export",
			"导出 FCPXML",
			"Export FCPXML",
			"Validate assets and return editable FCPXML for the host to save.",
			ExportRequest,
		),
	)
)


def tools(service):
	async def edit(arguments, context):
		request = EditRequest.model_validate(arguments)
		timeline = request.timeline
		for operation in request.edits:
			timeline = apply_timeline_edit(timeline, operation)
		return ToolOutput(content=timeline.model_dump(mode="json"), content_type="json")

	async def captions(arguments, context):
		request = CaptionRequest.model_validate(arguments)
		cues = parse_captions(request.content, request.input_format)
		if request.max_chars is not None:
			cues = resegment_captions(cues, request.max_chars)
		return ToolOutput(
			content={
				"captions": [cue.model_dump(mode="json") for cue in cues],
				"formatted": format_captions(cues, request.output_format),
			},
			content_type="json",
		)

	async def export(arguments, context):
		request = ExportRequest.model_validate(arguments)
		return ToolOutput(content=await export_fcpxml(service, request.spec, request.title), content_type="text")

	bindings: tuple[tuple[type[BaseModel], Callable[..., Any]], ...] = (
		(EditRequest, edit),
		(CaptionRequest, captions),
		(ExportRequest, export),
	)
	return [
		ToolDefinition.from_declaration(declaration, ToolExecution(execute=execute, is_read_only=True, timeout=360))
		for declaration, (_, execute) in zip(DECLARATIONS, bindings, strict=True)
	]

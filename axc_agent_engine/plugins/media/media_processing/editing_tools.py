"""Editing and interchange tools without additional engine services. 无额外引擎服务的编辑及交换工具。"""

from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition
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
		capability="media_processing_read",
		risk_level="safe",
		description=description,
		produces_file_changes=False,
	)
	for name, title, description in (
		("media_timeline_edit", "Edit timeline", "执行拆分、修剪、移动、波纹增删和轨道修改，返回待保存文档"),
		("media_captions_convert", "Convert captions", "导入导出 SRT/VTT/JSON 时间字幕，可按字符数重新分段"),
		("media_timeline_export", "Export FCPXML", "核对素材并返回可编辑 FCPXML，宿主负责保存 XML 与保留引用素材"),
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
		ToolDefinition(
			name=declaration.name,
			display_name=declaration.display_name,
			description=declaration.description,
			parameters=model.model_json_schema(),
			execute=execute,
			is_read_only=True,
			capability=declaration.capability,
			risk_level=declaration.risk_level,
			timeout=360,
		)
		for declaration, (model, execute) in zip(DECLARATIONS, bindings, strict=True)
	]

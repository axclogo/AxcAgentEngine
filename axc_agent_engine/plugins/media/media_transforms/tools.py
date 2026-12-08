"""Optional deterministic-transform tools. 可选确定性加工工具。"""

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict

from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.media.media_processing.contracts import (
	CaptionFileRequest,
	ContactSheetRequest,
	ExportBundleRequest,
	ImageRequest,
)


class PreviewRequest(BaseModel):
	model_config = ConfigDict(extra="forbid")
	path: str
	output: str


DECLARATIONS = tuple(
	ToolDeclaration(
		name,
		title,
		title_en,
		"media_processing_write",
		"moderate",
		description=description,
		parameters=model.model_json_schema(),
		invocation="agent",
		availability=None,
		produces_file_changes=True,
	)
	for name, title, title_en, description, model in (
		(
			"media_image_process",
			"处理图片",
			"Process image",
			"Crop, scale, rotate, mirror, annotate, mask or tile images while preserving the original.",
			ImageRequest,
		),
		(
			"media_video_preview",
			"视频预览",
			"Video preview",
			"Create a low-resolution H.264 preview without overwriting the source.",
			PreviewRequest,
		),
		(
			"media_contact_sheet",
			"联系表",
			"Contact sheet",
			"Extract timestamped review frames at explicit times.",
			ContactSheetRequest,
		),
		(
			"media_export_bundle",
			"导出媒体包",
			"Portable media export",
			"Export a self-contained ZIP with source assets, timeline, captions and FCPXML.",
			ExportBundleRequest,
		),
		(
			"media_caption_file",
			"字幕文件",
			"Caption file",
			"Convert caption files with explicit timing shifts, speed changes and resegmentation.",
			CaptionFileRequest,
		),
	)
)


def tools(service):
	async def image(arguments, context):
		result = await service.process_image(ImageRequest.model_validate(arguments))
		return ToolOutput(content=[info.model_dump(mode="json") for info in result], content_type="json")

	async def preview(arguments, context):
		request = PreviewRequest.model_validate(arguments)
		result = await service.preview(request.path, request.output)
		return ToolOutput(content=result.model_dump(mode="json"), content_type="json")

	async def sheet(arguments, context):
		result = await service.contact_sheet(ContactSheetRequest.model_validate(arguments))
		return ToolOutput(content=result.model_dump(mode="json"), content_type="json")

	async def export(arguments, context):
		result = await service.export_bundle(ExportBundleRequest.model_validate(arguments))
		return ToolOutput(content=result.model_dump(mode="json"), content_type="json")

	async def captions(arguments, context):
		result = await service.caption_file(CaptionFileRequest.model_validate(arguments))
		return ToolOutput(content=result.model_dump(mode="json"), content_type="json")

	bindings: tuple[tuple[type[BaseModel], Callable[..., Any]], ...] = (
		(ImageRequest, image),
		(PreviewRequest, preview),
		(ContactSheetRequest, sheet),
		(ExportBundleRequest, export),
		(CaptionFileRequest, captions),
	)
	return [
		ToolDefinition.from_declaration(item, ToolExecution(execute=execute, is_read_only=False, timeout=360))
		for item, (_, execute) in zip(DECLARATIONS, bindings, strict=True)
	]

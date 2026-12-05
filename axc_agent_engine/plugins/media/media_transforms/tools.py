"""Optional deterministic-transform tools. 可选确定性加工工具。"""

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict

from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition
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
		capability="media_processing_write",
		risk_level="moderate",
		description=description,
		produces_file_changes=True,
	)
	for name, title, description in (
		("media_image_process", "Process image", "图片裁剪、缩放、旋转、镜像、标注、打码、蒙版和宫格拆分，保留原图"),
		("media_video_preview", "Video preview", "生成低分辨率 H.264 预览，保留原始媒体，不覆盖已有文件"),
		("media_contact_sheet", "Contact sheet", "按明确时间点提取带时间标记的审查联系表"),
		("media_export_bundle", "Portable media export", "导出包含原素材、完整时间线、字幕和 FCPXML 的自包含 ZIP"),
		("media_caption_file", "Caption file", "转换字幕文件，可显式平移、变速和重新分段，禁止覆盖"),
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
		ToolDefinition(
			name=item.name,
			display_name=item.display_name,
			description=item.description,
			parameters=model.model_json_schema(),
			execute=execute,
			is_read_only=False,
			capability=item.capability,
			risk_level=item.risk_level,
			timeout=360,
		)
		for item, (model, execute) in zip(
			DECLARATIONS,
			bindings,
			strict=True,
		)
	]

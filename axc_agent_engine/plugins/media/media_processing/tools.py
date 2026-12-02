"""Typed Agent tools with explicit mutation semantics. 带明确变更语义的类型化 Agent 工具。"""

from pydantic import BaseModel, ConfigDict

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_output import ToolOutput

from .contracts import RenderSpec
from .editing_tools import DECLARATIONS as EDITING_DECLARATIONS
from .editing_tools import tools as editing_tools


class ProbeRequest(BaseModel):
	model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
	path: str


class RenderRequest(BaseModel):
	model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
	spec: RenderSpec


class ThumbnailRequest(BaseModel):
	model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
	path: str
	output: str
	at: float = 0


class ExtractAudioRequest(BaseModel):
	model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
	path: str
	output: str


DECLARATIONS = (
	ToolDeclaration(
		"media_processing_probe",
		"Probe",
		capability="media_processing_read",
		risk_level="safe",
		description="检查宿主工作区媒体的流、尺寸、时长与 SHA-256",
		produces_file_changes=False,
	),
	ToolDeclaration(
		"media_processing_render",
		"Render",
		capability="media_processing_write",
		risk_level="moderate",
		description="按顺序渲染裁切片段，可混入音乐及软字幕，输出新 MP4，禁止覆盖",
		produces_file_changes=True,
	),
	ToolDeclaration(
		"media_processing_thumbnail",
		"Thumbnail",
		capability="media_processing_write",
		risk_level="moderate",
		description="提取指定时间的视频帧到新 PNG 文件",
		produces_file_changes=True,
	),
	ToolDeclaration(
		"media_processing_extract_audio",
		"Extract Audio",
		capability="media_processing_write",
		risk_level="moderate",
		description="提取音轨到新 PCM WAV 文件",
		produces_file_changes=True,
	),
) + EDITING_DECLARATIONS
CAPABILITIES = (
	CapabilityDeclaration("media_processing_write", "moderate"),
	CapabilityDeclaration("media_processing_read", "safe"),
)


def tools(service):
	async def probe(arguments, context):
		request = ProbeRequest.model_validate(arguments)
		result = await service.probe(request.path)
		payload = result.model_dump(mode="json") if isinstance(result, BaseModel) else list(result)
		return ToolOutput(content=payload, content_type="json")

	async def render(arguments, context):
		request = RenderRequest.model_validate(arguments)
		result = await service.render(request.spec)
		payload = result.model_dump(mode="json") if isinstance(result, BaseModel) else list(result)
		return ToolOutput(content=payload, content_type="json")

	async def thumbnail(arguments, context):
		request = ThumbnailRequest.model_validate(arguments)
		result = await service.thumbnail(request.path, request.output, request.at)
		payload = result.model_dump(mode="json") if isinstance(result, BaseModel) else list(result)
		return ToolOutput(content=payload, content_type="json")

	async def extract_audio(arguments, context):
		request = ExtractAudioRequest.model_validate(arguments)
		result = await service.extract_audio(request.path, request.output)
		payload = result.model_dump(mode="json") if isinstance(result, BaseModel) else list(result)
		return ToolOutput(content=payload, content_type="json")

	bindings = (
		(probe, ProbeRequest, True),
		(render, RenderRequest, False),
		(thumbnail, ThumbnailRequest, False),
		(extract_audio, ExtractAudioRequest, False),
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
	] + editing_tools(service)

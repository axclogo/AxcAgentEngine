"""Typed Agent tools with explicit mutation semantics. 带明确变更语义的类型化 Agent 工具。"""

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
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
		"检查媒体",
		"Probe media",
		"media_processing_read",
		description="Inspect workspace media streams, dimensions, duration and SHA-256.",
		parameters=ProbeRequest.model_json_schema(),
		invocation="agent",
		availability=None,
	),
	ToolDeclaration(
		"media_processing_render",
		"渲染媒体",
		"Render media",
		"media_processing_write",
		"moderate",
		description="Render ordered clips with optional music and soft subtitles into a new MP4 without overwriting.",
		parameters=RenderRequest.model_json_schema(),
		invocation="agent",
		availability=None,
		produces_file_changes=True,
	),
	ToolDeclaration(
		"media_processing_thumbnail",
		"提取缩略图",
		"Extract thumbnail",
		"media_processing_write",
		"moderate",
		description="Extract a video frame at the requested time into a new PNG file.",
		parameters=ThumbnailRequest.model_json_schema(),
		invocation="agent",
		availability=None,
		produces_file_changes=True,
	),
	ToolDeclaration(
		"media_processing_extract_audio",
		"提取音轨",
		"Extract audio",
		"media_processing_write",
		"moderate",
		description="Extract the audio track into a new PCM WAV file.",
		parameters=ExtractAudioRequest.model_json_schema(),
		invocation="agent",
		availability=None,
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
		return ToolOutput(content=(await service.probe(request.path)).model_dump(mode="json"), content_type="json")

	async def render(arguments, context):
		request = RenderRequest.model_validate(arguments)
		return ToolOutput(content=(await service.render(request.spec)).model_dump(mode="json"), content_type="json")

	async def thumbnail(arguments, context):
		request = ThumbnailRequest.model_validate(arguments)
		result = await service.thumbnail(request.path, request.output, request.at)
		return ToolOutput(content=result.model_dump(mode="json"), content_type="json")

	async def extract_audio(arguments, context):
		request = ExtractAudioRequest.model_validate(arguments)
		result = await service.extract_audio(request.path, request.output)
		return ToolOutput(content=result.model_dump(mode="json"), content_type="json")

	bindings: tuple[tuple[Callable[..., Any], type[BaseModel], bool], ...] = (
		(probe, ProbeRequest, True),
		(render, RenderRequest, False),
		(thumbnail, ThumbnailRequest, False),
		(extract_audio, ExtractAudioRequest, False),
	)
	return [
		ToolDefinition.from_declaration(
			declaration,
			ToolExecution(execute=execute, is_read_only=read, timeout=360),
		)
		for declaration, (execute, _, read) in zip(DECLARATIONS[:4], bindings, strict=True)
	] + editing_tools(service)

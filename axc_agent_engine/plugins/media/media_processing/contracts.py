"""Public media processing, timeline and transform contracts. 公开媒体处理、时间线与加工契约。"""

from decimal import ROUND_HALF_UP, Decimal
from typing import Literal, Protocol, Self, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, model_validator

from axc_agent_engine.kernel import ServiceKey

__all__ = [
	"PROCESSING",
	"TRANSFORMS",
	"Caption",
	"CaptionFileRequest",
	"CaptionStyle",
	"ContactSheetRequest",
	"CropRegion",
	"ExportBundleRequest",
	"ImageMark",
	"ImageRegion",
	"ImageRequest",
	"MediaInfo",
	"MediaTrack",
	"MediaTransformPort",
	"Placement",
	"ProcessingPort",
	"RenderClip",
	"RenderSpec",
	"Timeline",
	"TimelineClip",
]


class MediaModel(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class MediaInfo(MediaModel):
	path: str
	sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
	duration: float = Field(ge=0)
	width: int = Field(ge=0)
	height: int = Field(ge=0)
	has_video: bool
	has_audio: bool


class CropRegion(MediaModel):
	x: int = Field(ge=0, strict=True)
	y: int = Field(ge=0, strict=True)
	width: int = Field(ge=2, multiple_of=2, strict=True)
	height: int = Field(ge=2, multiple_of=2, strict=True)


class CaptionStyle(MediaModel):
	font_path: str | None = None
	font_size: int = Field(default=32, ge=8, le=256)
	color: str = Field(default="#ffffff", pattern=r"^#[0-9a-fA-F]{6}$")
	background: str = Field(default="#000000", pattern=r"^#[0-9a-fA-F]{6}$")
	background_opacity: float = Field(default=0.6, ge=0, le=1)
	position: Literal["top", "center", "bottom"] = "bottom"
	margin: int = Field(default=16, ge=0)
	max_chars: int = Field(default=35, ge=1, le=200)
	highlight_color: str = Field(default="#ffd54a", pattern=r"^#[0-9a-fA-F]{6}$")
	highlight: str = ""
	animation: Literal["none", "fade"] = "none"


class Caption(MediaModel):
	start: float = Field(ge=0)
	end: float = Field(gt=0)
	text: str = Field(min_length=1)
	style: CaptionStyle | None = None

	@model_validator(mode="after")
	def interval(self) -> Self:
		if not self.text.strip():
			raise ValueError("Caption text must not be blank")
		if self.end <= self.start:
			raise ValueError("Caption end must follow start")
		return self


class MediaTrack(MediaModel):
	id: str = Field(min_length=1)
	kind: Literal["video", "image", "audio", "subtitle", "text"]
	order: int = 0
	visible: bool = True
	muted: bool = False
	locked: bool = False


class Placement(MediaModel):
	x: int = 0
	y: int = 0
	width: int | None = Field(default=None, ge=16, le=4096, multiple_of=2)
	height: int | None = Field(default=None, ge=16, le=4096, multiple_of=2)
	opacity: float = Field(default=1, ge=0, le=1)

	@model_validator(mode="after")
	def dimensions(self) -> Self:
		if (self.width is None) != (self.height is None):
			raise ValueError("Placement requires both width and height")
		return self


class TimelineClip(MediaModel):
	id: str = Field(min_length=1)
	track_id: str = Field(min_length=1)
	kind: Literal["video", "image", "audio", "subtitle", "text"]
	source: str | None = Field(default=None, min_length=1)
	start: float = Field(ge=0)
	duration: float = Field(gt=0)
	source_start: float = Field(default=0, ge=0)
	speed: float = Field(default=1, ge=0.25, le=4)
	volume: float = Field(default=1, ge=0, le=2)
	fade_in: float = Field(default=0, ge=0)
	fade_out: float = Field(default=0, ge=0)
	audio_fade_in: float | None = Field(default=None, ge=0)
	audio_fade_out: float | None = Field(default=None, ge=0)
	placement: Placement = Field(default_factory=Placement)
	crop: CropRegion | None = None
	text: str = ""
	style: CaptionStyle | None = None

	@model_validator(mode="after")
	def content(self) -> Self:
		if self.kind in ("video", "image", "audio") and self.source is None:
			raise ValueError("Media clips require a source")
		if self.kind in ("subtitle", "text") and (not self.text.strip() or self.source is not None):
			raise ValueError("Text clips require text, without a media source")
		if self.kind in ("image", "subtitle", "text") and (self.source_start or self.speed != 1):
			raise ValueError("Static clips cannot seek or change playback speed")
		if max(self.fade_in, self.fade_out, self.audio_fade_in or 0, self.audio_fade_out or 0) > self.duration:
			raise ValueError("Fades cannot exceed clip duration")
		return self


class Timeline(MediaModel):
	tracks: tuple[MediaTrack, ...] = Field(min_length=1)
	clips: tuple[TimelineClip, ...] = Field(min_length=1)
	duration: float = Field(gt=0)

	@model_validator(mode="after")
	def references(self) -> Self:
		tracks = {track.id: track for track in self.tracks}
		if len(tracks) != len(self.tracks) or len({clip.id for clip in self.clips}) != len(self.clips):
			raise ValueError("Duplicate timeline track or clip ID")
		for clip in self.clips:
			if clip.track_id not in tracks or tracks[clip.track_id].kind != clip.kind:
				raise ValueError("Timeline clip references a missing or incompatible track")
			if clip.start + clip.duration > self.duration + 1e-8:
				raise ValueError("Timeline clip extends beyond document duration")
		return self

	@property
	def visible_clips(self) -> tuple[TimelineClip, ...]:
		tracks = {track.id: track for track in self.tracks}
		return tuple(
			sorted(
				(clip for clip in self.clips if tracks[clip.track_id].visible),
				key=lambda clip: (tracks[clip.track_id].order, clip.start, clip.id),
			)
		)


class ImageRegion(MediaModel):
	x: int = Field(ge=0)
	y: int = Field(ge=0)
	width: int = Field(gt=0)
	height: int = Field(gt=0)


class ImageMark(MediaModel):
	region: ImageRegion
	kind: Literal["rectangle", "ellipse", "blur", "mask"]
	color: str = Field(default="#ff0000", pattern=r"^#[0-9a-fA-F]{6}$")
	width: int = Field(default=3, ge=1, le=64)


class ImageRequest(MediaModel):
	path: str
	output: str
	crop: ImageRegion | None = None
	width: int | None = Field(default=None, ge=1, le=8192)
	height: int | None = Field(default=None, ge=1, le=8192)
	rotation: Literal[0, 90, 180, 270] = 0
	flip_horizontal: bool = False
	flip_vertical: bool = False
	rows: int = Field(default=1, ge=1, le=16)
	columns: int = Field(default=1, ge=1, le=16)
	marks: tuple[ImageMark, ...] = ()

	@model_validator(mode="after")
	def dimensions(self) -> Self:
		if (self.width is None) != (self.height is None):
			raise ValueError("Resize requires both width and height")
		return self


class ContactSheetRequest(MediaModel):
	path: str
	output: str
	times: tuple[float, ...] = Field(min_length=1, max_length=100)
	columns: int = Field(default=4, ge=1, le=10)
	cell_width: int = Field(default=320, ge=32, le=1024)


class CaptionFileRequest(MediaModel):
	path: str
	output: str
	input_format: Literal["srt", "vtt", "json"]
	output_format: Literal["srt", "vtt", "json"]
	max_chars: int | None = Field(default=None, ge=1)
	offset: float = 0
	scale: float = Field(default=1, gt=0)


@runtime_checkable
class MediaTransformPort(Protocol):
	async def process_image(self, request: ImageRequest) -> tuple[MediaInfo, ...]: ...
	async def contact_sheet(self, request: ContactSheetRequest) -> MediaInfo: ...
	async def preview(self, path: str, output: str) -> MediaInfo: ...
	async def caption_file(self, request: CaptionFileRequest) -> MediaInfo: ...
	async def export_bundle(self, request: "ExportBundleRequest") -> MediaInfo: ...


TRANSFORMS = ServiceKey[MediaTransformPort]("media.transforms.v1", MediaTransformPort)


class RenderClip(MediaModel):
	path: str = Field(min_length=1)
	start: float = Field(default=0, ge=0)
	duration: float = Field(gt=0)
	image: bool = False
	crop: CropRegion | None = None
	audio_volume: float = Field(default=1, ge=0, le=2)
	speed: float = Field(default=1, ge=0.25, le=4)
	audio_fade_in: float = Field(default=0, ge=0)
	audio_fade_out: float = Field(default=0, ge=0)


class RenderSpec(MediaModel):
	clips: tuple[RenderClip, ...] = ()
	output: str = Field(min_length=1)
	width: int = Field(default=1280, ge=16, le=4096, multiple_of=2)
	height: int = Field(default=720, ge=16, le=4096, multiple_of=2)
	fps: int = Field(default=24, ge=1, le=60)
	music: str | None = None
	music_volume: float = Field(default=0.2, ge=0, le=2)
	subtitles: str | None = None
	timeline: Timeline | None = None
	captions: tuple[Caption, ...] = ()
	subtitle_mode: Literal["soft", "burn"] = "soft"
	caption_style: CaptionStyle = Field(default_factory=CaptionStyle)

	@property
	def frame_durations(self) -> tuple[float, ...]:
		"""Round cumulative cuts, not each duration. 舍入累计切点，避免逐片段误差累积。"""
		position, previous, durations = Decimal(0), 0, []
		for clip in self.clips:
			position += Decimal(str(clip.duration)) * self.fps
			boundary = int(position.to_integral_value(rounding=ROUND_HALF_UP))
			if boundary <= previous:
				raise ValueError("Every clip must occupy at least one output frame")
			durations.append((boundary - previous) / self.fps)
			previous = boundary
		return tuple(durations)

	@model_validator(mode="after")
	def validate_frame_cuts(self) -> Self:
		if bool(self.clips) == (self.timeline is not None):
			raise ValueError("Choose either ordered clips or a multitrack timeline")
		_ = self.frame_durations
		if self.timeline is not None:
			for clip in self.timeline.visible_clips:
				if self.frame_at(clip.start + clip.duration) <= self.frame_at(clip.start):
					raise ValueError("Every visible clip must occupy at least one output frame")
		if any(caption.end > self.duration + 0.001 for caption in self.captions):
			raise ValueError("Caption extends beyond rendered duration")
		return self

	def frame_at(self, seconds: float) -> int:
		return int((Decimal(str(seconds)) * self.fps).to_integral_value(rounding=ROUND_HALF_UP))

	@property
	def duration(self) -> float:
		if self.timeline is not None:
			return self.frame_at(self.timeline.duration) / self.fps
		return sum(self.frame_durations)


@runtime_checkable
class ProcessingPort(Protocol):
	async def probe(self, path: str) -> MediaInfo: ...
	async def render(self, spec: RenderSpec) -> MediaInfo: ...
	async def thumbnail(self, path: str, output: str, at: float = 0) -> MediaInfo: ...
	async def extract_audio(self, path: str, output: str) -> MediaInfo: ...


PROCESSING = ServiceKey[ProcessingPort]("media.processing.v1", ProcessingPort)


class ExportBundleRequest(MediaModel):
	spec: RenderSpec
	output: str
	title: str = Field(default="Video project", min_length=1)

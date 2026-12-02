"""Explicit optional host API; no automatic activation. 显式可选宿主接口，不自动激活。"""

from .contracts import (
	PROCESSING,
	TRANSFORMS,
	Caption,
	CaptionFileRequest,
	CaptionStyle,
	ContactSheetRequest,
	CropRegion,
	ExportBundleRequest,
	ImageMark,
	ImageRegion,
	ImageRequest,
	MediaInfo,
	MediaTrack,
	MediaTransformPort,
	Placement,
	ProcessingPort,
	RenderClip,
	RenderSpec,
	Timeline,
	TimelineClip,
)
from .fcpxml import export_fcpxml
from .ffmpeg import (
	FFmpegProcessor,
)
from .plugin import (
	MediaProcessingPlugin,
	processing_plugin,
	transforms_plugin,
)
from .subtitles import format_captions, parse_captions, resegment_captions
from .timeline_edit import TimelineEdit, apply_timeline_edit

__all__ = [
	"PROCESSING",
	"TRANSFORMS",
	"Caption",
	"CaptionFileRequest",
	"CaptionStyle",
	"ContactSheetRequest",
	"CropRegion",
	"ExportBundleRequest",
	"FFmpegProcessor",
	"ImageMark",
	"ImageRegion",
	"ImageRequest",
	"MediaInfo",
	"MediaProcessingPlugin",
	"MediaTrack",
	"MediaTransformPort",
	"Placement",
	"ProcessingPort",
	"RenderClip",
	"RenderSpec",
	"Timeline",
	"TimelineClip",
	"TimelineEdit",
	"apply_timeline_edit",
	"export_fcpxml",
	"format_captions",
	"parse_captions",
	"processing_plugin",
	"resegment_captions",
	"transforms_plugin",
]

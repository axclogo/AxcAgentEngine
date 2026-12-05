"""Media tools work without project or production services. 媒体工具不依赖项目或制作服务。"""

import pytest
from pydantic import ValidationError

from axc_agent_engine.host import AgentModels, PluginRegistry, ReActPlugin, RunOptions, create_host
from axc_agent_engine.kernel import ServiceKey
from axc_agent_engine.plugins.media.media_processing.host import (
	CropRegion,
	FFmpegProcessor,
	MediaProcessingPlugin,
	RenderClip,
	RenderSpec,
	processing_plugin,
)
from axc_agent_engine.plugins.media.media_review.host import (
	REVIEW,
	Finding,
	FindingLocation,
	ReviewPort,
	ReviewReport,
	ReviewRules,
	review_plugin,
)
from tests.docs.models import ScriptedModel, tool


def write_split_image(root):
	pixels = (bytes((255, 0, 0)) * 32 + bytes((0, 0, 255)) * 32) * 32
	(root / "split.ppm").write_bytes(b"P6\n64 32\n255\n" + pixels)


async def test_crop_and_trim_tool_works_without_workstation(media_root):
	write_split_image(media_root)
	processor = FFmpegProcessor(media_root)
	registry = PluginRegistry()
	registry.register_plugins((ReActPlugin, MediaProcessingPlugin))
	host = create_host(plugin_registry=registry, runtime_plugins=(processing_plugin(processor), review_plugin()))
	try:
		config = media_root / "clipper.yaml"
		config.write_text(
			"name: clipper\nruntime:\n  allowed_capabilities: [media_processing_write]\nplugins:\n"
			"  react: {enabled: true}\n  media_processing: {enabled: true}\n"
		)
		spec = RenderSpec(
			clips=(
				RenderClip(path="split.ppm", duration=0.3, image=True, crop=CropRegion(x=32, y=0, width=32, height=32)),
			),
			output="cropped.mp4",
			width=32,
			height=32,
			fps=10,
		)
		model = ScriptedModel([[tool("media_processing_render", {"spec": spec.model_dump(mode="json")})], "cropped"])
		agent = await host.load_agent_template(config).instantiate(models=AgentModels(default=model))
		await agent.run("Extract the right half", options=RunOptions(stream=False))
		report = await host.capabilities.require(REVIEW).review(
			"cropped.mp4", ReviewRules(duration=0.3, width=32, height=32)
		)
		assert report.passed
		rgb = await processor._command(
			processor._args()
			+ [
				"-i",
				str(media_root / "cropped.mp4"),
				"-frames:v",
				"1",
				"-f",
				"rawvideo",
				"-pix_fmt",
				"rgb24",
				"-threads",
				"1",
				"pipe:1",
			]
		)
		assert len(rgb) == 32 * 32 * 3 and max(rgb[0::3]) < 30 and min(rgb[2::3]) > 200
		with pytest.raises(LookupError):
			host.capabilities.require(ServiceKey("video.production.v1"))
	finally:
		await host.close()
		await processor.close()


async def test_audio_and_still_image_review_are_independent(media_root):
	processor = FFmpegProcessor(media_root)
	host = create_host(runtime_plugins=(processing_plugin(processor), review_plugin()))
	try:
		review: ReviewPort = host.capabilities.require(REVIEW)
		audio = await processor.extract_audio("source.mp4", "audio.wav")
		report: ReviewReport = await review.review(
			"audio.wav", ReviewRules(require_video=False, duration=audio.duration)
		)
		assert report.passed and set(report.checks) == {"audio_stream", "duration"}
		await processor.thumbnail("source.mp4", "frame.png")
		report: ReviewReport = await review.review("frame.png", ReviewRules(require_audio=False, width=64, height=64))
		assert report.passed and set(report.checks) == {"video_stream", "dimensions"}
		failed = await review.review("audio.wav", ReviewRules(require_video=False, duration=2, tolerance=0.01))
		finding = next(item for item in failed.findings if item.code == "duration")
		assert not failed.passed and finding.expected == 2 and finding.actual == audio.duration
		assert finding.location.component == "media"
	finally:
		await host.close()
		await processor.close()


async def test_crop_bounds_fail_without_publishing_output(media_root):
	processor = FFmpegProcessor(media_root)
	try:
		with pytest.raises(ValueError, match="Crop region"):
			await processor.render(
				RenderSpec(
					clips=(
						RenderClip(path="source.mp4", duration=0.2, crop=CropRegion(x=50, y=0, width=32, height=32)),
					),
					output="invalid.mp4",
				)
			)
		assert not (media_root / "invalid.mp4").exists() and not list(media_root.glob(".render-*"))
	finally:
		await processor.close()


def test_review_rules_and_locations_have_explicit_boundaries():
	with pytest.raises(ValidationError, match="both width and height"):
		ReviewRules(width=32)
	with pytest.raises(ValidationError, match="at least one"):
		ReviewRules(require_video=False, require_audio=False)
	with pytest.raises(ValidationError, match="cannot precede"):
		FindingLocation(component="subtitle", start=2, end=1)
	finding = Finding(
		code="subtitle.placement",
		message="Text covers the subject",
		location=FindingLocation(component="subtitle", asset_id="clip-2", start=0.1, end=0.3, track_index=2),
		evidence=("frame-001.png",),
	)
	assert Finding.model_validate_json(finding.model_dump_json()) == finding


async def test_reviewer_exception_is_not_converted_to_quality_feedback(media_root):
	class BrokenReviewer:
		async def review(self, media, brief):
			raise RuntimeError("Reviewer service unavailable")

	processor = FFmpegProcessor(media_root)
	host = create_host(runtime_plugins=(processing_plugin(processor), review_plugin(BrokenReviewer())))
	try:
		with pytest.raises(RuntimeError, match="unavailable"):
			await host.capabilities.require(REVIEW).review("source.mp4", ReviewRules(semantic=True), "Check the shot")
	finally:
		await host.close()
		await processor.close()

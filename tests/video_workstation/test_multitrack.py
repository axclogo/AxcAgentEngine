"""Real multitrack, captions and source speed acceptance. 真实多轨、字幕和变速验收。"""

import array

import pytest

from axc_agent_engine.plugins.media.media_processing.contracts import (
	Caption,
	CaptionStyle,
	MediaTrack,
	Placement,
	RenderClip,
	RenderSpec,
	Timeline,
	TimelineClip,
)
from axc_agent_engine.plugins.media.media_processing.host import FFmpegProcessor


def timeline():
	return Timeline(
		duration=0.8,
		tracks=(MediaTrack(id="v", kind="video"), MediaTrack(id="a", kind="audio")),
		clips=(
			TimelineClip(id="v1", track_id="v", kind="video", source="source.mp4", start=0.2, duration=0.4),
			TimelineClip(
				id="a1",
				track_id="a",
				kind="audio",
				source="source.mp4",
				start=0.1,
				duration=0.4,
				volume=0.5,
				fade_in=0.1,
				fade_out=0.1,
			),
		),
	)


async def pixels(processor, path, at):
	return await processor._command(
		processor._args()
		+ [
			"-i",
			path,
			"-ss",
			str(at),
			"-frames:v",
			"1",
			"-an",
			"-f",
			"rawvideo",
			"-pix_fmt",
			"rgb24",
			"-threads",
			"1",
			"pipe:1",
		]
	)


async def test_multitrack_gaps_audio_offsets_and_restart_inputs(media_root):
	processor = FFmpegProcessor(media_root)
	try:
		result = await processor.render(
			RenderSpec(timeline=timeline(), output="multi.mp4", width=64, height=64, fps=10)
		)
		assert abs(result.duration - 0.8) < 0.025
		before, during = await pixels(processor, result.path, 0), await pixels(processor, result.path, 0.3)
		assert max(before) < 8 and during[2] > 180 and during[0] < 8
		pcm = await processor._command(
			processor._args()
			+ ["-i", result.path, "-vn", "-f", "s16le", "-c:a", "pcm_s16le", "-threads", "1", "pipe:1"]
		)
		samples = array.array("h", pcm)
		assert max(abs(value) for value in samples[:4800]) < 10
		assert max(abs(value) for value in samples[14400:24000]) > 100
	finally:
		await processor.close()


async def test_burned_caption_changes_actual_pixels_and_cleans_scratch(media_root, media_font):
	processor = FFmpegProcessor(media_root)
	try:
		result = await processor.render(
			RenderSpec(
				clips=(RenderClip(path="source.mp4", duration=0.4),),
				output="caption.mp4",
				width=64,
				height=64,
				fps=10,
				captions=(Caption(start=0, end=0.4, text="Hi"),),
				subtitle_mode="burn",
				caption_style=CaptionStyle(font_path="font.ttf", font_size=12, margin=4),
			)
		)
		data = await pixels(processor, result.path, 0.2)
		assert sum(data[index] > 180 and data[index + 1] > 180 for index in range(0, len(data), 3)) > 10
		assert not list(media_root.glob(".render-*"))
	finally:
		await processor.close()


async def test_layer_placement_and_speed(media_root):
	processor = FFmpegProcessor(media_root)
	try:
		document = Timeline(
			duration=0.4,
			tracks=(MediaTrack(id="v", kind="video"),),
			clips=(
				TimelineClip(
					id="small",
					track_id="v",
					kind="video",
					source="source.mp4",
					start=0,
					duration=0.4,
					speed=0.5,
					placement=Placement(x=32, y=32, width=32, height=32),
				),
			),
		)
		result = await processor.render(RenderSpec(timeline=document, output="pip.mp4", width=64, height=64, fps=10))
		data = await pixels(processor, result.path, 0.2)
		assert max(data[:3]) < 8 and data[(48 * 64 + 48) * 3 + 2] > 180
	finally:
		await processor.close()


async def test_burn_missing_font_fails_without_output(media_root):
	processor = FFmpegProcessor(media_root)
	try:
		with pytest.raises(ValueError, match="font_path"):
			await processor.render(
				RenderSpec(
					clips=(RenderClip(path="source.mp4", duration=0.4),),
					output="bad.mp4",
					captions=(Caption(start=0, end=0.2, text="Hi"),),
					subtitle_mode="burn",
					width=64,
					height=64,
				)
			)
		assert not (media_root / "bad.mp4").exists() and not list(media_root.glob(".render-*"))
	finally:
		await processor.close()

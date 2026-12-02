"""Stream timing and audio controls on actual files. 用实际文件验证流时间与音量控制。"""

import array
import json

import pytest

from axc_agent_engine.plugins.media.media_processing.host import FFmpegProcessor, RenderClip, RenderSpec


async def streams(processor, path):
	data = await processor._command([processor._ffprobe, "-v", "error", "-show_streams", "-of", "json", str(path)])
	return {item["codec_type"]: item for item in json.loads(data)["streams"]}


async def short_audio(processor):
	await processor._command(
		processor._args()
		+ [
			"-f",
			"lavfi",
			"-i",
			"color=c=blue:s=64x64:r=10:d=0.5",
			"-f",
			"lavfi",
			"-i",
			"sine=frequency=400:sample_rate=48000:duration=0.1",
			"-c:v",
			"libx264",
			"-threads",
			"1",
			"-c:a",
			"aac",
			str(processor.root / "short.mp4"),
		]
	)


@pytest.mark.parametrize("start", [0, 0.2])
async def test_short_or_exhausted_audio_is_padded_to_video(media_root, start):
	processor = FFmpegProcessor(media_root)
	try:
		await short_audio(processor)
		result = await processor.render(
			RenderSpec(
				clips=(RenderClip(path="short.mp4", start=start, duration=0.3),),
				output="padded.mp4",
				width=64,
				height=64,
				fps=10,
			)
		)
		actual = await streams(processor, result.path)
		assert abs(float(actual["audio"]["duration"]) - 0.3) < 0.025
		assert abs(float(actual["video"]["start_time"])) < 0.001
		assert not list(media_root.glob(".render-*"))
	finally:
		await processor.close()


async def test_fractional_frame_cuts_do_not_accumulate_drift(media_root):
	processor = FFmpegProcessor(media_root)
	try:
		result = await processor.render(
			RenderSpec(
				clips=(RenderClip(path="source.mp4", duration=0.14),) * 10,
				output="cuts.mp4",
				width=64,
				height=64,
				fps=10,
			)
		)
		actual = await streams(processor, result.path)
		assert int(actual["video"]["nb_frames"]) == 14
		assert abs(float(actual["audio"]["duration"]) - 1.4) < 0.025
	finally:
		await processor.close()


async def test_out_of_range_subtitles_fail_without_publishing(media_root):
	processor = FFmpegProcessor(media_root)
	try:
		(media_root / "long.srt").write_text("1\n00:00:00,000 --> 00:00:10,000\nToo long\n")
		with pytest.raises(ValueError, match="Subtitle"):
			await processor.render(
				RenderSpec(
					clips=(RenderClip(path="source.mp4", duration=0.4),),
					output="bad-subtitle.mp4",
					width=64,
					height=64,
					fps=10,
					subtitles="long.srt",
				)
			)
		assert not (media_root / "bad-subtitle.mp4").exists()
		assert not list(media_root.glob(".render-*"))
	finally:
		await processor.close()


async def test_zero_volume_is_real_silence(media_root):
	processor = FFmpegProcessor(media_root)
	try:
		result = await processor.render(
			RenderSpec(
				clips=(RenderClip(path="source.mp4", duration=0.4, audio_volume=0),),
				output="muted.mp4",
				width=64,
				height=64,
				fps=10,
			)
		)
		pcm = await processor._command(
			processor._args()
			+ [
				"-i",
				result.path,
				"-vn",
				"-f",
				"s16le",
				"-c:a",
				"pcm_s16le",
				"-threads",
				"1",
				"pipe:1",
			]
		)
		samples = array.array("h", pcm)
		assert samples and max(abs(value) for value in samples) == 0
	finally:
		await processor.close()


def test_subframe_clips_are_rejected_instead_of_silently_dropped():
	with pytest.raises(ValueError, match="one output frame"):
		RenderSpec(clips=(RenderClip(path="source.mp4", duration=0.01),), output="tiny.mp4", fps=24)


async def test_long_audio_cannot_hide_missing_video_frames(media_root):
	processor = FFmpegProcessor(media_root)
	try:
		await processor._command(
			processor._args()
			+ [
				"-f",
				"lavfi",
				"-i",
				"color=c=blue:s=64x64:r=10:d=0.1",
				"-f",
				"lavfi",
				"-i",
				"sine=frequency=400:sample_rate=48000:duration=0.5",
				"-c:v",
				"libx264",
				"-threads",
				"1",
				"-c:a",
				"aac",
				str(media_root / "short-video.mp4"),
			]
		)
		with pytest.raises(ValueError, match="video frames"):
			await processor.render(
				RenderSpec(
					clips=(RenderClip(path="short-video.mp4", duration=0.4),),
					output="incomplete.mp4",
					width=64,
					height=64,
					fps=10,
				)
			)
		assert not (media_root / "incomplete.mp4").exists() and not list(media_root.glob(".render-*"))
	finally:
		await processor.close()

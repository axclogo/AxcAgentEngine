"""Real bounded FFmpeg operations and cleanup. 真实且限制资源的 FFmpeg 操作与清理。"""

import asyncio
import json
import sys

import pytest

from axc_agent_engine.plugins.media.media_processing.host import (
	FFmpegProcessor,
	MediaInfo,
	MediaTransformPort,
	ProcessingPort,
	RenderClip,
	RenderSpec,
)


async def test_render_trim_mix_subtitle_thumbnail_and_audio(media_root):
	processor = FFmpegProcessor(media_root)
	assert isinstance(processor, ProcessingPort) and isinstance(processor, MediaTransformPort)
	try:
		original: MediaInfo = await processor.probe("source.mp4")
		assert original.has_video and original.has_audio and original.width == 64
		await processor.extract_audio("source.mp4", "music.wav")
		await processor.thumbnail("source.mp4", "frame.png", 0.1)
		(media_root / "words.srt").write_text("1\n00:00:00,000 --> 00:00:00,400\nHello\n")
		spec = RenderSpec(
			clips=(
				RenderClip(path="source.mp4", start=0.1, duration=0.2),
				RenderClip(path="frame.png", duration=0.2, image=True),
			),
			output="mixed.mp4",
			width=64,
			height=64,
			fps=10,
			music="music.wav",
			subtitles="words.srt",
		)
		result = await processor.render(spec)
		assert result.has_video and result.has_audio and abs(result.duration - 0.4) < 0.15
		assert result.sha256 == (await processor.probe("mixed.mp4")).sha256
		data = json.loads(
			await processor._command(
				[processor._ffprobe, "-v", "error", "-show_streams", "-of", "json", str(media_root / "mixed.mp4")]
			)
		)
		assert any(item["codec_type"] == "subtitle" for item in data["streams"])
		with pytest.raises(FileExistsError):
			await processor.render(spec)
		assert not list(media_root.glob(".render-*")) and not list(media_root.glob(".extract-*"))
	finally:
		await processor.close()


async def test_missing_invalid_and_outside_workspace_inputs_fail(media_root):
	processor = FFmpegProcessor(media_root)
	assert isinstance(processor, ProcessingPort) and isinstance(processor, MediaTransformPort)
	try:
		with pytest.raises(ValueError, match="outside"):
			await processor.probe(str(media_root.parent / "foreign.mp4"))
		with pytest.raises(FileNotFoundError):
			await processor.probe("missing.mp4")
		with pytest.raises(ValueError, match="beyond"):
			await processor.render(RenderSpec(clips=(RenderClip(path="source.mp4", duration=2),), output="bad.mp4"))
		assert not (media_root / "bad.mp4").exists() and not list(media_root.glob(".render-*"))
	finally:
		await processor.close()
	with pytest.raises(RuntimeError, match="closed"):
		await processor.probe("source.mp4")
	with pytest.raises(FileNotFoundError, match="installed"):
		FFmpegProcessor(media_root, ffmpeg="no-such-ffmpeg-binary")


async def test_timeout_and_cancellation_join_the_child_process(media_root):
	processor = FFmpegProcessor(media_root, timeout=0.1)
	try:
		with pytest.raises(TimeoutError):
			await processor._command([sys.executable, "-c", "import time; time.sleep(30)"])
		assert not processor._processes
		operation = asyncio.create_task(processor._command([sys.executable, "-c", "import time; time.sleep(30)"]))
		while not processor._processes:
			await asyncio.sleep(0.005)
		children = tuple(processor._processes)
		operation.cancel()
		with pytest.raises(asyncio.CancelledError):
			await operation
		assert not processor._processes and all(child.returncode is not None for child in children)
	finally:
		await processor.close()

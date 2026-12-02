"""Portable export and previously missing media cases. 可迁移导出与遗漏媒体情形的回归。"""

import json
from pathlib import Path
from xml.etree.ElementTree import fromstring
from zipfile import ZipFile

import pytest

from axc_agent_engine.plugins.media.media_processing.host import (
	CaptionFileRequest,
	ExportBundleRequest,
	MediaTrack,
	Placement,
	RenderClip,
	RenderSpec,
	Timeline,
	TimelineClip,
	parse_captions,
)
from tests.video_workstation.suite import open_media_suite
from tests.video_workstation.test_multitrack import pixels


async def test_portable_bundle_carries_originals_captions_and_replays_in_new_workspace(media_root):
	(media_root / "words.srt").write_text("1\n00:00:00,100 --> 00:00:00,300\nhello\n")
	async with open_media_suite(media_root) as work:
		spec = RenderSpec(
			clips=(RenderClip(path="source.mp4", duration=0.4),),
			music="source.mp4",
			subtitles="words.srt",
			output="film.mp4",
			width=64,
			height=64,
			fps=10,
		)
		bundle = await work.processor.export_bundle(ExportBundleRequest(spec=spec, output="editable.zip"))
		with ZipFile(bundle.path) as archive:
			assert "subtitles.srt" in archive.namelist() and "timeline.json" in archive.namelist()
			root = fromstring(archive.read("timeline.fcpxml"))
			assert all(item.attrib["src"].startswith("media/") for item in root.findall(".//media-rep"))
			exported = media_root / "relocated"
			exported.mkdir()
			archive.extractall(exported)
		with pytest.raises(FileExistsError):
			await work.processor.export_bundle(ExportBundleRequest(spec=spec, output="editable.zip"))
	assert not list(media_root.glob(".export-*"))
	async with open_media_suite(exported) as work:
		spec = RenderSpec.model_validate_json((exported / "timeline.json").read_text())
		media = await work.processor.render(spec)
		assert media.has_audio and media.has_video
		for name, digest in json.loads((exported / "manifest.json").read_text()).items():
			assert (await work.processor.probe(name)).sha256 == digest


async def test_transparent_overlay_retains_underlying_video(media_root):
	from PIL import Image

	image = Image.new("RGBA", (64, 64))
	for x in range(32):
		for y in range(64):
			image.putpixel((x, y), (255, 0, 0, 255))
	image.save(media_root / "alpha.png")
	async with open_media_suite(media_root) as work:
		document = Timeline(
			duration=0.4,
			tracks=(MediaTrack(id="v", kind="video"), MediaTrack(id="i", kind="image", order=1)),
			clips=(
				TimelineClip(id="v", track_id="v", kind="video", source="source.mp4", start=0, duration=0.4),
				TimelineClip(
					id="i", track_id="i", kind="image", source="alpha.png", start=0, duration=0.4, placement=Placement()
				),
			),
		)
		media = await work.processor.render(
			RenderSpec(timeline=document, output="alpha.mp4", width=64, height=64, fps=10)
		)
		data = await pixels(work.processor, media.path, 0.2)
		assert data[(32 * 64 + 8) * 3] > 180
		assert data[(32 * 64 + 48) * 3 + 2] > 180


async def test_caption_file_retimes_and_closed_processor_refuses_text_work(media_root):
	(media_root / "in.srt").write_text("1\n00:00:00,000 --> 00:00:00,400\nhello world\n")
	async with open_media_suite(media_root) as work:
		result = await work.processor.caption_file(
			CaptionFileRequest(
				path="in.srt",
				output="out.json",
				input_format="srt",
				output_format="json",
				offset=0.2,
				scale=2,
				max_chars=5,
			)
		)
		cues = parse_captions(Path(result.path).read_text(), "json")
		assert cues[0].start == 0.2 and cues[-1].end == 1 and "".join(c.text for c in cues) == "hello world"
		await work.processor.close()
		with pytest.raises(RuntimeError, match="closed"):
			await work.processor.caption_file(
				CaptionFileRequest(path="in.srt", output="closed.json", input_format="srt", output_format="json")
			)
		assert not (media_root / "closed.json").exists()


@pytest.mark.parametrize("content,format", [("", "srt"), ('{"segments": []}', "json"), ("WEBVTT", "vtt")])
def test_empty_caption_input_is_explicit_error(content, format):
	with pytest.raises(ValueError, match="no cues"):
		parse_captions(content, format)


async def test_display_rotation_drives_crop_dimensions(media_root):
	from axc_agent_engine.plugins.media.media_processing.host import CropRegion

	async with open_media_suite(media_root) as work:
		await work.processor._command(
			work.processor._args()
			+ [
				"-i",
				str(media_root / "source.mp4"),
				"-vf",
				"scale=64:32,setsar=1",
				"-c:v",
				"libx264",
				"-threads",
				"1",
				"-c:a",
				"copy",
				str(media_root / "wide.mp4"),
			]
		)
		await work.processor._command(
			work.processor._args()
			+ [
				"-display_rotation",
				"90",
				"-i",
				str(media_root / "wide.mp4"),
				"-c",
				"copy",
				str(media_root / "rotated.mp4"),
			]
		)
		info = await work.processor.probe("rotated.mp4")
		assert (info.width, info.height) == (32, 64)
		result = await work.processor.render(
			RenderSpec(
				clips=(RenderClip(path="rotated.mp4", duration=0.4, crop=CropRegion(x=0, y=32, width=32, height=32)),),
				output="cropped.mp4",
				width=32,
				height=32,
				fps=10,
			)
		)
		assert (result.width, result.height) == (32, 32)


async def test_text_layer_uses_its_placement(media_root, media_font):
	from axc_agent_engine.plugins.media.media_processing.host import CaptionStyle

	async with open_media_suite(media_root) as work:
		document = Timeline(
			duration=0.4,
			tracks=(MediaTrack(id="t", kind="text"),),
			clips=(
				TimelineClip(
					id="t",
					track_id="t",
					kind="text",
					text="Hi",
					start=0,
					duration=0.4,
					placement=Placement(x=32, y=32, width=32, height=32),
					style=CaptionStyle(font_path=media_font, font_size=12, margin=2),
				),
			),
		)
		result = await work.processor.render(
			RenderSpec(timeline=document, output="placed.mp4", width=64, height=64, fps=10)
		)
		data = await pixels(work.processor, result.path, 0.2)
		assert max(data[: 32 * 64 * 3]) < 8
		assert sum(value > 180 for value in data[32 * 64 * 3 :]) > 20


async def test_completed_caption_recipe_cannot_be_retried_or_reconciled(media_root):
	from axc_agent_engine.extensions.errors import StateConflictError
	from axc_agent_engine.plugins.media.media_workflow.host import MediaRecipe, RecipeStep

	(media_root / "words.srt").write_text("1\n00:00:00,000 --> 00:00:00,400\nhello\n")
	async with open_media_suite(media_root) as work:
		recipe = work.workflow.save_recipe(
			MediaRecipe(
				id="captions",
				title="Captions",
				steps=(
					RecipeStep(
						id="c",
						operation="captions",
						arguments={
							"path": "words.srt",
							"output": "words.json",
							"input_format": "srt",
							"output_format": "json",
						},
					),
				),
			),
			0,
		)
		run = work.workflow.start(recipe, {})
		result = await work.workflow.advance(run.id)
		assert result.status == "succeeded" and (media_root / "words.json").exists()
		with pytest.raises(StateConflictError, match="interrupted"):
			await work.workflow.retry(run.id)
		with pytest.raises(StateConflictError, match="uncertain"):
			await work.workflow.reconcile(run.id, ("words.json",))


async def test_editable_export_rounds_timeline_end_without_rejecting_original_cuts(media_root):
	from axc_agent_engine.plugins.media.media_processing.host import export_fcpxml

	async with open_media_suite(media_root) as work:
		document = Timeline(
			duration=0.44,
			tracks=(MediaTrack(id="v", kind="video"),),
			clips=(TimelineClip(id="v", track_id="v", kind="video", source="source.mp4", start=0, duration=0.44),),
		)
		spec = RenderSpec(timeline=document, output="aligned.mp4", width=64, height=64, fps=10)
		xml = fromstring(await export_fcpxml(work.processor, spec))
		assert xml.find(".//sequence").attrib["duration"] == "2/5s"
		assert xml.find(".//asset-clip").attrib["duration"] == "2/5s"
		assert abs((await work.processor.render(spec)).duration - 0.4) < 0.025

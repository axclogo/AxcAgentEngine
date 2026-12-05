"""Library, interchange and image operations through public composition. 通过公开装配验证素材库、交换与图片操作。"""

from xml.etree.ElementTree import fromstring

import pytest

from axc_agent_engine.extensions.errors import StateConflictError
from axc_agent_engine.plugins.media.media_assets.host import AssetImport, AssetLibraryPort, AssetRecord
from axc_agent_engine.plugins.media.media_processing.host import (
	TRANSFORMS,
	Caption,
	ContactSheetRequest,
	ImageMark,
	ImageRegion,
	ImageRequest,
	MediaTrack,
	Timeline,
	TimelineClip,
	TimelineEdit,
	apply_timeline_edit,
	export_fcpxml,
	format_captions,
	parse_captions,
	resegment_captions,
)
from axc_agent_engine.plugins.video.video_production.host import ProductionSpec
from axc_agent_engine.plugins.video.video_project.host import Asset, Project
from tests.video_workstation.suite import open_media_suite


async def test_asset_import_retention_revision_search_and_reopen(media_root):
	async with open_media_suite(media_root) as work:
		assert isinstance(work.assets, AssetLibraryPort)
		asset: AssetRecord = await work.assets.import_file(
			AssetImport(
				path="source.mp4",
				name="Blue clip",
				kind="video",
				tags=("blue",),
				provenance="host upload",
				license="user owned",
			)
		)
		assert asset.path != str(media_root / "source.mp4")
		assert (await work.processor.probe(asset.path)).sha256 == asset.sha256
		assert work.assets.search("blue", kind="video", tag="blue") == (asset,)
		work.assets.pin("project/version1", (asset.id,))
		work.assets.update(asset.id, 1, {"archived": True})
		assert not work.assets.search()
		with pytest.raises(StateConflictError, match="unreferenced"):
			work.asset_store.purge(asset.id)
		with pytest.raises(StateConflictError):
			work.assets.update(asset.id, 1, {"name": "Stale"})
	async with open_media_suite(media_root) as work:
		assert work.assets.read(asset.id).archived
		assert work.assets.usage()["used_bytes"] == asset.size
		work.asset_store.release("project/version1")
		work.asset_store.purge(asset.id)
		assert work.assets.usage()["used_bytes"] == 0 and (media_root / "source.mp4").exists()


async def test_image_grid_crop_marks_sheet_and_preview(media_root):
	from PIL import Image

	async with open_media_suite(media_root) as work:
		transforms = work.host.capabilities.require(TRANSFORMS)
		await work.processor.thumbnail("source.mp4", "source.png")
		outputs = await transforms.process_image(
			ImageRequest(
				path="source.png",
				output="cells.png",
				columns=2,
				width=64,
				height=32,
				marks=(ImageMark(region=ImageRegion(x=0, y=0, width=32, height=32), kind="mask", color="#ff0000"),),
			)
		)
		assert len(outputs) == 2 and all(item.width == 32 and item.height == 32 for item in outputs)
		with Image.open(outputs[0].path) as image:
			assert image.getpixel((8, 8))[:3] == (255, 0, 0)
		with pytest.raises(FileExistsError):
			await transforms.process_image(ImageRequest(path="source.png", output="cells.png", columns=2))
		sheet = await transforms.contact_sheet(
			ContactSheetRequest(path="source.mp4", output="sheet.png", times=(0, 0.2), columns=2, cell_width=64)
		)
		assert sheet.width == 128 and sheet.height == 84
		preview = await transforms.preview("source.mp4", "preview.mp4")
		assert preview.has_video and preview.has_audio
		assert not list(media_root.glob(".image-*")) and not list(media_root.glob(".sheet-*"))


def test_caption_formats_segmentation_and_timeline_edits():
	cues = (Caption(start=0, end=1, text="hello world"),)
	for format in ("srt", "vtt", "json"):
		assert parse_captions(format_captions(cues, format), format) == cues
	parts = resegment_captions(cues, 5)
	assert "".join(item.text for item in parts) == cues[0].text and parts[-1].end == 1
	document = Timeline(
		duration=2,
		tracks=(MediaTrack(id="v", kind="video"),),
		clips=(TimelineClip(id="a", track_id="v", kind="video", source="asset", start=0, duration=2),),
	)
	split = apply_timeline_edit(document, TimelineEdit(action="split", target="a", at=1, new_id="b"))
	assert split.clips[1].source_start == 1
	removed = apply_timeline_edit(split, TimelineEdit(action="remove", target="a", ripple=True))
	assert removed.clips[0].start == 0 and removed.clips[0].source_start == 1
	locked = apply_timeline_edit(split, TimelineEdit(action="track", target="v", changes={"locked": True}))
	with pytest.raises(ValueError, match="locked"):
		apply_timeline_edit(locked, TimelineEdit(action="remove", target="a"))


async def test_multitrack_project_restart_production_and_editable_export(media_root):
	async with open_media_suite(media_root) as work:
		info = await work.processor.probe("source.mp4")
		edit = Timeline(
			duration=0.6,
			tracks=(MediaTrack(id="v", kind="video"), MediaTrack(id="a", kind="audio")),
			clips=(
				TimelineClip(id="v", track_id="v", kind="video", source="source", start=0.1, duration=0.4),
				TimelineClip(id="a", track_id="a", kind="audio", source="source", start=0.2, duration=0.3, volume=0.5),
			),
		)
		work.projects.save(
			Project(
				id="edit",
				title="Editable",
				assets=(Asset(id="source", kind="video", path=info.path, sha256=info.sha256, source="host"),),
				edit_timeline=edit,
			),
			0,
		)
		record = work.production.prepare(
			ProductionSpec(project_id="edit", project_revision=1, output="film.mp4", width=64, height=64, fps=10)
		)
	async with open_media_suite(media_root) as work:
		result = await work.production.advance(record.id)
		assert result.status == "ready" and result.render.timeline.duration == 0.6
		xml = await export_fcpxml(work.processor, result.render, "Editable & reusable")
		root = fromstring(xml)
		assert len(root.findall(".//asset-clip")) == 2
		assert root.find(".//project").attrib["name"] == "Editable & reusable"
		assert root.find(".//media-rep").attrib["src"].startswith("file:///")
		assert len(root.findall(".//asset")) == 1


async def test_asset_quota_failure_removes_copy_and_retains_source(media_root):
	from axc_agent_engine.host import create_host
	from axc_agent_engine.plugins.media.media_assets.host import ASSETS, SQLiteAssetStore, assets_plugin
	from axc_agent_engine.plugins.media.media_processing.host import FFmpegProcessor, processing_plugin

	processor = FFmpegProcessor(media_root)
	store = SQLiteAssetStore(media_root / "small.db", media_root, quota_bytes=1)
	host = create_host(runtime_plugins=(processing_plugin(processor), assets_plugin(store)))
	try:
		with pytest.raises(StateConflictError, match="quota"):
			await host.capabilities.require(ASSETS).import_file(
				AssetImport(path="source.mp4", name="too big", kind="video", provenance="host")
			)
		assert store.all() == () and not list((media_root / "assets").iterdir())
		assert (media_root / "source.mp4").exists()
	finally:
		await host.close()
		await processor.close()
		store.close()


def test_library_directory_cannot_redirect_writes_outside_workspace(tmp_path):
	from axc_agent_engine.plugins.media.media_assets.host import SQLiteAssetStore

	root, outside = tmp_path / "workspace", tmp_path / "outside"
	root.mkdir()
	outside.mkdir()
	(root / "assets").symlink_to(outside, target_is_directory=True)
	with pytest.raises(ValueError, match="workspace"):
		SQLiteAssetStore(root / "library.db", root, quota_bytes=100)
	assert not list(outside.iterdir()) and not (root / "library.db").exists()


def test_blank_caption_text_fails_before_render():
	with pytest.raises(ValueError, match="blank"):
		Caption(start=0, end=1, text=" \n ")


def test_split_with_explicit_audio_fades_retains_valid_clip_contracts():
	document = Timeline(
		duration=0.4,
		tracks=(MediaTrack(id="v", kind="video"),),
		clips=(
			TimelineClip(
				id="v",
				track_id="v",
				kind="video",
				source="asset",
				start=0,
				duration=0.4,
				audio_fade_in=0.3,
				audio_fade_out=0.3,
			),
		),
	)
	result = apply_timeline_edit(document, TimelineEdit(action="split", target="v", at=0.2, new_id="right"))
	assert Timeline.model_validate_json(result.model_dump_json()) == result
	assert result.clips[0].audio_fade_in == 0.2 and result.clips[0].audio_fade_out == 0
	assert result.clips[1].audio_fade_in == 0 and result.clips[1].audio_fade_out == 0.2

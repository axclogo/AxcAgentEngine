"""Pinned inputs survive interruption without paid resubmission. 固定输入在中断后保留，不重复付费提交。"""

import array

import pytest

from axc_agent_engine.extensions.errors import StateConflictError
from axc_agent_engine.plugins.media.media_generation.host import GenerationRequest
from axc_agent_engine.plugins.video.video_project.host import Clip, Shot
from tests.video_workstation.conftest import open_workstation
from tests.video_workstation.test_production import asset_project, specification, storyboard


@pytest.mark.parametrize("generated", [False, True])
async def test_retry_checks_original_inputs_after_host_restart(media_root, generated):
	async with open_workstation(media_root) as work:
		jobs = {}
		if generated:
			job = await work.generation.authorize(
				GenerationRequest(provider="fixture", model="test", kind="video", prompt="blue")
			)
			jobs = {"shot": job.id}
		project = storyboard() if generated else await asset_project(work)
		work.projects.save(project, 0)
		record = work.production.prepare(specification(jobs=jobs))

		async def interrupt_render(spec):
			raise TimeoutError("Interrupted before output publication")

		work.processor.render = interrupt_render
		with pytest.raises(TimeoutError):
			await work.production.advance(record.id)
		record = work.production.read(record.id)
		assert record.status == "rendering" and record.input_hashes
		path = media_root / record.render.clips[0].path
		original = path.read_bytes()
		path.write_bytes(original + b"changed")
	async with open_workstation(media_root) as work:
		with pytest.raises(StateConflictError, match="input content changed"):
			await work.production.retry_render(record.id)
		assert not (media_root / "film.mp4").exists()
		path.write_bytes(original)
		assert (await work.production.retry_render(record.id)).status == "reviewing"
		result = await work.production.advance(record.id)
		assert result.status == "ready" and result.input_hashes == record.input_hashes
		assert work.provider.submissions == 0
		assert result.media.sha256 == (await work.processor.probe("film.mp4")).sha256


async def test_bad_local_input_prevents_paid_generation(media_root):
	async with open_workstation(media_root) as work:
		project = await asset_project(work)
		project = storyboard().model_copy(
			update={
				"assets": project.assets,
				"shots": (Shot(id="local", scene_id="s", prompt="blue", duration=0.2, asset_id="source"),)
				+ storyboard().shots,
			}
		)
		work.projects.save(project, 0)
		job = await work.generation.authorize(
			GenerationRequest(provider="fixture", model="test", kind="video", prompt="blue")
		)
		record = work.production.prepare(specification(jobs={"shot": job.id}))
		with (media_root / "source.mp4").open("ab") as target:
			target.write(b"changed")
		with pytest.raises(StateConflictError, match="content changed"):
			await work.production.advance(record.id)
		assert work.provider.submissions == 0 and work.generation.read(job.id).status == "authorized"
		assert (await work.production.cancel(record.id)).status == "cancelled"
		assert work.generation.read(job.id).status == "cancelled"


async def test_project_audio_selection_survives_revision_and_render(media_root):
	async with open_workstation(media_root) as work:
		project = await asset_project(work)
		project = project.model_copy(update={"timeline": (Clip(asset_id="source", duration=0.4, audio_volume=0),)})
		work.projects.save(project, 0)
		record = work.production.prepare(specification(music_volume=0.7))
	async with open_workstation(media_root) as work:
		result = await work.production.advance(record.id)
		assert result.status == "ready"
		assert result.render.clips[0].audio_volume == 0 and result.render.music_volume == 0.7
		pcm = await work.processor._command(
			work.processor._args()
			+ [
				"-i",
				result.media.path,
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
		assert pcm and max(abs(value) for value in array.array("h", pcm)) == 0


async def test_changed_first_frame_prevents_charging_and_role_is_required(media_root):
	from axc_agent_engine.plugins.video.video_project.host import Asset

	async with open_workstation(media_root) as work:
		info = await work.processor.thumbnail("source.mp4", "first.png")
		asset = Asset(id="first", kind="image", path=info.path, sha256=info.sha256, source="host")
		project = storyboard().model_copy(
			update={"assets": (asset,), "shots": (storyboard().shots[0].model_copy(update={"first_frame": "first"}),)}
		)
		work.projects.save(project, 0)
		request = GenerationRequest(
			provider="fixture", model="test", kind="video", prompt="blue", references=(info.path,)
		)
		job = await work.generation.authorize(request)
		with pytest.raises(ValueError, match="first_frame"):
			work.production.prepare(specification(jobs={"shot": job.id}))
		await work.generation.cancel(job.id)
		job = await work.generation.authorize(request.model_copy(update={"reference_roles": {"first_frame": (0,)}}))
		record = work.production.prepare(specification(jobs={"shot": job.id}))
		path = media_root / "first.png"
		original = path.read_bytes()
		path.write_bytes(original + b"changed")
		with pytest.raises(StateConflictError, match="content changed"):
			await work.production.advance(record.id)
		assert work.provider.submissions == 0
		path.write_bytes(original)
		assert (await work.production.advance(record.id)).status == "ready"
		assert work.provider.submissions == 1

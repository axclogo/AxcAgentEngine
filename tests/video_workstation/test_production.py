"""Restart, cancellation, evidence and review through the public host. 通过公开宿主验证重启、取消、证据与审查。"""

import pytest

from axc_agent_engine.extensions.errors import StateConflictError
from axc_agent_engine.plugins.media.media_generation.host import GenerationRequest
from axc_agent_engine.plugins.media.media_review.host import Finding, SemanticReviewer
from axc_agent_engine.plugins.video.video_production.host import ProductionPort, ProductionRecord, ProductionSpec
from axc_agent_engine.plugins.video.video_project.host import Asset, Clip, Project, Scene, Shot
from tests.video_workstation.conftest import FixtureProvider, open_workstation


def storyboard():
	return Project(
		id="film",
		title="Film",
		script="A blue frame",
		scenes=(Scene(id="s", description="blue"),),
		shots=(Shot(id="shot", scene_id="s", prompt="blue", duration=0.4),),
	)


def specification(**changes):
	return ProductionSpec(
		project_id="film", project_revision=1, output="film.mp4", width=64, height=64, fps=10, **changes
	)


async def asset_project(work):
	info = await work.processor.probe("source.mp4")
	asset = Asset(id="source", kind="video", path=info.path, sha256=info.sha256, source="host")
	return Project(
		id="film",
		title="Film",
		script="A blue frame",
		assets=(asset,),
		timeline=(Clip(asset_id=asset.id, duration=0.4),),
	)


async def test_unknown_generation_resumes_in_fresh_host_without_duplicate_write(media_root):
	provider = FixtureProvider(media_root, uncertain=True)
	async with open_workstation(media_root, provider=provider) as work:
		work.projects.save(storyboard(), 0)
		job = await work.generation.authorize(
			GenerationRequest(provider="fixture", model="test", kind="video", prompt="blue")
		)
		assert isinstance(work.production, ProductionPort)
		record: ProductionRecord = work.production.prepare(specification(jobs={"shot": job.id}))
		with pytest.raises(TimeoutError):
			await work.production.advance(record.id)
		assert work.production.read(record.id).status == "generating"
		assert provider.submissions == 1
	async with open_workstation(media_root) as work:
		result = await work.production.advance(record.id)
		assert result.status == "ready" and work.provider.submissions == 0
		assert result.media.sha256 == result.review.media.sha256
		assert work.production.read(record.id) == result


async def test_cancel_running_generation_is_durable(media_root):
	async with open_workstation(media_root, provider=FixtureProvider(media_root, running=True)) as work:
		work.projects.save(storyboard(), 0)
		job = await work.generation.authorize(
			GenerationRequest(provider="fixture", model="test", kind="video", prompt="blue")
		)
		assert isinstance(work.production, ProductionPort)
		record: ProductionRecord = work.production.prepare(specification(jobs={"shot": job.id}))
		assert (await work.production.advance(record.id)).status == "generating"
		assert (await work.production.cancel(record.id)).status == "cancelled"
		assert work.generation.read(job.id).status == "cancelled"
		assert not (media_root / "film.mp4").exists()
	async with open_workstation(media_root) as work:
		assert (await work.production.advance(record.id)).status == "cancelled"


async def test_lost_render_receipt_requires_host_evidence_after_restart(media_root):
	async with open_workstation(media_root) as work:
		work.projects.save(await asset_project(work), 0)
		record = work.production.prepare(specification())
		render = work.processor.render

		async def render_then_lose_receipt(spec):
			await render(spec)
			raise TimeoutError("Output committed; receipt unavailable")

		work.processor.render = render_then_lose_receipt
		with pytest.raises(TimeoutError):
			await work.production.advance(record.id)
		assert work.production.read(record.id).status == "rendering"
	async with open_workstation(media_root) as work:
		with pytest.raises(StateConflictError, match="reconciliation"):
			await work.production.advance(record.id)
		with pytest.raises(FileExistsError):
			await work.production.retry_render(record.id)
		receipt = await work.processor.probe("film.mp4")
		await work.production.reconcile_render(record.id, receipt)
		result = await work.production.advance(record.id)
		assert result.status == "ready" and result.media == receipt


async def test_changed_pinned_asset_is_not_rendered(media_root):
	async with open_workstation(media_root) as work:
		project = await asset_project(work)
		work.projects.save(project, 0)
		record = work.production.prepare(specification())
		with (media_root / "source.mp4").open("ab") as target:
			target.write(b"changed")
		with pytest.raises(StateConflictError, match="content changed"):
			await work.production.advance(record.id)
		assert not (media_root / "film.mp4").exists()


async def test_semantic_configuration_fails_before_generation(media_root):
	async with open_workstation(media_root) as work:
		work.projects.save(await asset_project(work), 0)
		with pytest.raises(ValueError, match="Semantic"):
			work.production.prepare(specification(semantic_review=True))
		assert not (media_root / "film.mp4").exists() and work.provider.submissions == 0


async def test_rejected_review_is_not_claimed_as_success(media_root):
	class Reviewer:
		async def review(self, media, brief):
			assert media.sha256 and brief.startswith("A blue frame\nPinned project requirements")
			assert '"timeline"' in brief and '"asset_id": "source"' in brief
			return (Finding(code="visual.brief", message="Fixture deliberately rejects the candidate"),)

	assert isinstance(Reviewer(), SemanticReviewer)
	async with open_workstation(media_root, reviewer=Reviewer()) as work:
		work.projects.save(await asset_project(work), 0)
		record = work.production.prepare(specification(semantic_review=True))
		result = await work.production.advance(record.id)
		assert result.status == "rejected" and not result.review.passed
		assert "semantic" in result.review.checks and (media_root / "film.mp4").exists()
		assert (await work.production.advance(record.id)) == result


async def test_known_generation_failure_is_persisted_as_terminal(media_root):
	from axc_agent_engine.plugins.media.media_generation.host import GenerationResult

	class FailedProvider(FixtureProvider):
		async def submit(self, request, idempotency_key, quote):
			return GenerationResult(remote_id=idempotency_key, status="failed", error="Fixture generation rejected")

	async with open_workstation(media_root, provider=FailedProvider(media_root)) as work:
		work.projects.save(storyboard(), 0)
		job = await work.generation.authorize(
			GenerationRequest(provider="fixture", model="test", kind="video", prompt="blue")
		)
		assert isinstance(work.production, ProductionPort)
		record: ProductionRecord = work.production.prepare(specification(jobs={"shot": job.id}))
		with pytest.raises(StateConflictError, match="failed"):
			await work.production.advance(record.id)
		assert work.production.read(record.id).status == "failed"
		assert (await work.production.advance(record.id)).status == "failed"
		assert not (media_root / "film.mp4").exists()


@pytest.mark.parametrize("shutdown", [False, True])
async def test_production_cancel_or_host_close_stops_active_request(media_root, shutdown):
	import asyncio

	async with open_workstation(media_root) as work:
		work.projects.save(await asset_project(work), 0)
		service = work.production
		record = service.prepare(specification())
		entered, released = asyncio.Event(), asyncio.Event()

		async def waiting_render(spec):
			entered.set()
			try:
				await asyncio.Future()
			finally:
				released.set()

		work.processor.render = waiting_render
		operation = asyncio.create_task(service.advance(record.id))
		await asyncio.wait_for(entered.wait(), 5)
		if shutdown:
			await work.host.close()
			assert work.productions.read(record.id).status == "rendering"
		else:
			assert (await service.cancel(record.id)).status == "cancelled"
		with pytest.raises(asyncio.CancelledError):
			await operation
		assert released.is_set() and not (media_root / "film.mp4").exists()
		assert (await work.processor.probe("source.mp4")).has_video


async def test_timeline_crop_is_pinned_in_project_and_production(media_root):
	from axc_agent_engine.plugins.media.media_processing.host import CropRegion

	async with open_workstation(media_root) as work:
		project = await asset_project(work)
		crop = CropRegion(x=16, y=16, width=32, height=32)
		clip = project.timeline[0].model_copy(update={"crop": crop})
		work.projects.save(project.model_copy(update={"timeline": (clip,)}), 0)
		result = await work.production.advance(work.production.prepare(specification()).id)
		assert result.status == "ready" and result.render.clips[0].crop == crop
		assert work.projects.read("film", 1).project.timeline[0].crop == crop
	async with open_workstation(media_root) as work:
		assert work.production.read(result.id).render.clips[0].crop == crop

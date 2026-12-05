"""Host-driven production steps; no worker pool or second Agent loop. 宿主驱动制作步骤，无额外工作池或 Agent 循环。"""

import asyncio
import json
from dataclasses import dataclass
from uuid import uuid4

from axc_agent_engine.extensions.errors import StateConflictError
from axc_agent_engine.plugins.media.media_generation.contracts import GenerationPort
from axc_agent_engine.plugins.media.media_processing.contracts import MediaInfo, ProcessingPort, RenderClip, RenderSpec
from axc_agent_engine.plugins.media.media_review.contracts import ReviewPort, ReviewRules
from axc_agent_engine.plugins.video.video_project.contracts import ProjectPort

from .contracts import ProductionRecord, ProductionSpec
from .store import SQLiteProductionStore


@dataclass(frozen=True)
class ProductionServices:
	projects: ProjectPort
	generation: GenerationPort
	processing: ProcessingPort
	review: ReviewPort


class ProductionService:
	def __init__(self, store: SQLiteProductionStore, services: ProductionServices):
		self._store, self._services = store, services
		self._gate = asyncio.Lock()
		self._active: tuple[str, asyncio.Task] | None = None
		self._closed = False

	def prepare(self, spec: ProductionSpec) -> ProductionRecord:
		if self._closed:
			raise RuntimeError("Production service is closed")
		spec = ProductionSpec.model_validate(spec.model_dump())
		revision = self._services.projects.read(spec.project_id, spec.project_revision)
		project = revision.project
		shots = {shot.id: shot for shot in project.shots}
		if not set(spec.jobs) <= shots.keys() or len(set(spec.jobs.values())) != len(spec.jobs):
			raise ValueError("Generation jobs must map distinct jobs to existing shots")
		if (project.timeline or project.edit_timeline is not None) and spec.jobs:
			raise ValueError("An explicit asset timeline cannot contain unresolved generation jobs")
		if not project.timeline and not project.shots and project.edit_timeline is None:
			raise ValueError("Production requires a timeline or storyboard")
		self._validate_jobs(project, spec)
		if (
			not project.timeline
			and project.edit_timeline is None
			and any(shot.asset_id is None and shot.id not in spec.jobs for shot in project.shots)
		):
			raise ValueError("Every shot needs a selected asset or authorized generation job")
		assets = {asset.id: asset for asset in project.assets}
		for identifier, kind in ((spec.music_asset, "audio"), (spec.subtitle_asset, "subtitle")):
			if identifier is not None and (identifier not in assets or assets[identifier].kind != kind):
				raise ValueError(f"Missing or incorrectly typed {kind} asset")
		rules = ReviewRules(
			duration=project.edit_timeline.duration
			if project.edit_timeline
			else sum(item.duration for item in project.timeline or project.shots),
			width=spec.width,
			height=spec.height,
			semantic=spec.semantic_review,
		)
		self._services.review.validate(rules, _review_brief(project))
		return self._store.create(
			ProductionRecord(id=uuid4().hex, revision=1, spec=spec, project=revision, status="prepared")
		)

	def _validate_jobs(self, project, spec):
		shots = {shot.id: shot for shot in project.shots}
		assets = {asset.id: asset for asset in project.assets}
		for shot_id, job_id in spec.jobs.items():
			shot, job = shots[shot_id], self._services.generation.read(job_id)
			prompt = shot.image_prompt if job.request.kind == "image" and shot.image_prompt else shot.prompt
			if job.request.kind not in ("image", "video") or job.request.prompt != prompt:
				raise ValueError("Authorized generation does not match the pinned shot")
			if shot.asset_id is not None:
				raise ValueError("A shot cannot select both an asset and a generation job")
			references = _shot_references(project, shot)
			if not {assets[identifier].path for identifier in references} <= set(job.request.references):
				raise ValueError("Authorized job is missing pinned character, scene or frame references")
			for role in ("first_frame", "last_frame"):
				identifier = getattr(shot, role)
				paths = {job.request.references[index] for index in job.request.reference_roles.get(role, ())}
				if identifier is not None and assets[identifier].path not in paths:
					raise ValueError(f"Authorized job is missing its {role} role")

	def read(self, production_id: str) -> ProductionRecord:
		return self._store.read(production_id)

	def _change(self, record: ProductionRecord, **changes) -> ProductionRecord:
		payload = record.model_dump(round_trip=True)
		updated = ProductionRecord.model_validate({**payload, **changes, "revision": record.revision + 1})
		return self._store.update(updated, record.revision)

	async def _generate(self, record: ProductionRecord) -> bool:
		complete = True
		for job_id in record.spec.jobs.values():
			job = self._services.generation.read(job_id)
			if job.status == "authorized":
				job = await self._services.generation.submit(job_id)
			elif job.status not in ("succeeded", "failed", "cancelled"):
				job = await self._services.generation.refresh(job_id)
			if job.status in ("failed", "cancelled", "cancel_pending"):
				if job.status in ("failed", "cancelled"):
					self._change(record, status="failed", error=f"Generation {job.id}: {job.status}")
				raise StateConflictError(f"Production generation job is {job.status}: {job.id}")
			complete = complete and job.status == "succeeded"
		return complete

	async def _assets(self, record: ProductionRecord):
		project, spec = record.project.project, record.spec
		assets = {asset.id: asset for asset in project.assets}
		selected = (
			{clip.asset_id for clip in project.timeline}
			if project.timeline
			else {shot.asset_id for shot in project.shots if shot.asset_id is not None}
		)
		selected.update(identifier for identifier in (spec.music_asset, spec.subtitle_asset) if identifier is not None)
		if project.edit_timeline is not None:
			selected = {clip.source for clip in project.edit_timeline.visible_clips if clip.source is not None}
			selected.update(
				identifier for identifier in (spec.music_asset, spec.subtitle_asset) if identifier is not None
			)
		for shot in project.shots:
			if shot.id in spec.jobs:
				selected.update(_shot_references(project, shot))
		for identifier in selected:
			asset = assets[identifier]
			info = await self._services.processing.probe(asset.path)
			if info.sha256 != asset.sha256:
				raise StateConflictError(f"Pinned asset content changed: {asset.id}")
		return assets

	def _render_spec(self, record: ProductionRecord, assets) -> RenderSpec:
		project, spec = record.project.project, record.spec
		if project.edit_timeline is not None:
			return self._edit_render_spec(record, assets)
		clips = []
		if project.timeline:
			clips = [
				RenderClip(
					path=assets[clip.asset_id].path,
					start=clip.start,
					duration=clip.duration,
					image=assets[clip.asset_id].kind == "image",
					crop=clip.crop,
					audio_volume=clip.audio_volume,
				)
				for clip in project.timeline
			]
		else:
			clips = [self._shot_clip(shot, assets, spec) for shot in project.shots]
		return RenderSpec(
			clips=tuple(clips),
			output=spec.output,
			width=spec.width,
			height=spec.height,
			fps=spec.fps,
			music=assets[spec.music_asset].path if spec.music_asset else None,
			music_volume=spec.music_volume,
			subtitles=assets[spec.subtitle_asset].path if spec.subtitle_asset else None,
			subtitle_mode=spec.subtitle_mode,
			caption_style=spec.caption_style,
		)

	def _shot_clip(self, shot, assets, spec):
		if shot.asset_id is not None:
			asset = assets[shot.asset_id]
			return RenderClip(
				path=asset.path, duration=shot.duration, image=asset.kind == "image", audio_volume=shot.audio_volume
			)
		job = self._services.generation.read(spec.jobs[shot.id])
		if job.result is None or len(job.result.outputs) != 1:
			raise ValueError("Choose one generated candidate as a project asset before production")
		return RenderClip(
			path=job.result.outputs[0],
			duration=shot.duration,
			image=job.request.kind == "image",
			audio_volume=shot.audio_volume,
		)

	def _edit_render_spec(self, record, assets):
		spec, timeline = record.spec, record.project.project.edit_timeline
		clips = tuple(
			clip.model_copy(update={"source": assets[clip.source].path}) if clip.source else clip
			for clip in timeline.clips
		)
		return RenderSpec(
			timeline=timeline.model_copy(update={"clips": clips}),
			output=spec.output,
			width=spec.width,
			height=spec.height,
			fps=spec.fps,
			subtitle_mode=spec.subtitle_mode,
			caption_style=spec.caption_style,
			music_volume=spec.music_volume,
			music=assets[spec.music_asset].path if spec.music_asset else None,
			subtitles=assets[spec.subtitle_asset].path if spec.subtitle_asset else None,
		)

	async def _input_hashes(self, render):
		paths = {clip.path for clip in render.clips}
		paths.update(path for path in (render.music, render.subtitles) if path is not None)
		if render.timeline is not None:
			paths.update(clip.source for clip in render.timeline.visible_clips if clip.source is not None)
			paths.update(
				clip.style.font_path
				for clip in render.timeline.visible_clips
				if clip.style is not None and clip.style.font_path is not None
			)
		if render.caption_style.font_path:
			paths.add(render.caption_style.font_path)
		return {path: (await self._services.processing.probe(path)).sha256 for path in sorted(paths)}

	async def advance(self, production_id: str) -> ProductionRecord:
		return await self._run(production_id, lambda: self._advance(production_id))

	async def _advance(self, production_id: str) -> ProductionRecord:
		record = self.read(production_id)
		if record.status in ("ready", "rejected", "failed", "cancelled"):
			return record
		if record.status in ("rendering", "cancelling"):
			raise StateConflictError(f"Production is {record.status}; explicit reconciliation or cancellation required")
		if record.status == "prepared":
			record = self._change(record, status="generating")
		if record.status == "generating":
			assets = await self._assets(record)
			if not await self._generate(record):
				return record
			render = self._render_spec(record, assets)
			rules = ReviewRules(
				duration=render.timeline.duration if render.timeline else sum(clip.duration for clip in render.clips),
				width=render.width,
				height=render.height,
				semantic=record.spec.semantic_review,
			)
			record = self._change(
				record,
				status="rendering",
				render=render.model_dump(),
				rules=rules.model_dump(),
				input_hashes=await self._input_hashes(render),
			)
			media = await self._services.processing.render(render)
			record = self._change(record, status="reviewing", media=media.model_dump())
		return await self._review(record)

	async def _review(self, record: ProductionRecord) -> ProductionRecord:
		assert record.media is not None and record.rules is not None
		report = await self._services.review.review(
			record.media.path, record.rules, _review_brief(record.project.project)
		)
		if report.media.sha256 != record.media.sha256:
			raise StateConflictError("Rendered output changed before review")
		return self._change(
			record, status="ready" if report.passed else "rejected", review=report.model_dump(round_trip=True)
		)

	async def reconcile_render(self, production_id: str, receipt: MediaInfo) -> ProductionRecord:
		return await self._run(production_id, lambda: self._reconcile_render(production_id, receipt))

	async def _reconcile_render(self, production_id: str, receipt: MediaInfo) -> ProductionRecord:
		record = self.read(production_id)
		if record.status != "rendering":
			raise StateConflictError("Only an uncertain render can be reconciled")
		assert record.render is not None
		actual = await self._services.processing.probe(record.render.output)
		if actual != receipt:
			raise ValueError("Host receipt does not match the actual render output")
		return self._change(record, status="reviewing", media=actual.model_dump())

	async def retry_render(self, production_id: str) -> ProductionRecord:
		return await self._run(production_id, lambda: self._retry_render(production_id))

	async def _retry_render(self, production_id: str) -> ProductionRecord:
		record = self.read(production_id)
		if record.status != "rendering":
			raise StateConflictError("Only an interrupted render can be retried")
		assert record.render is not None
		if await self._input_hashes(record.render) != record.input_hashes:
			raise StateConflictError("Pinned render input content changed; create a new production")
		media = await self._services.processing.render(record.render)
		return self._change(record, status="reviewing", media=media.model_dump())

	async def cancel(self, production_id: str) -> ProductionRecord:
		await self._interrupt(production_id)
		return await self._run(production_id, lambda: self._cancel(production_id))

	async def _cancel(self, production_id: str) -> ProductionRecord:
		record = self.read(production_id)
		if record.status in ("ready", "rejected", "cancelled"):
			return record
		record = self._change(record, status="cancelling")
		for job_id in record.spec.jobs.values():
			job = await self._services.generation.cancel(job_id)
			if job.status not in ("cancelled", "failed", "succeeded"):
				return record
		return self._change(record, status="cancelled")

	async def _run(self, production_id, operation):
		async with self._gate:
			if self._closed:
				raise RuntimeError("Production service is closed")
			task = asyncio.create_task(operation())
			self._active = (production_id, task)
			try:
				return await task
			finally:
				self._active = None

	async def _interrupt(self, production_id):
		active = self._active
		if active is None or active[0] != production_id:
			return
		active[1].cancel()
		try:
			await active[1]
		except asyncio.CancelledError:
			current = asyncio.current_task()
			assert current is not None
			if current.cancelling():
				raise

	async def close(self) -> None:
		self._closed = True
		if self._active is not None:
			await self._interrupt(self._active[0])
		async with self._gate:
			pass


def _review_brief(project):
	contract = project.model_dump(mode="json", exclude={"assets"})
	return project.script + "\nPinned project requirements / 固定项目要求:\n" + json.dumps(contract, ensure_ascii=False)


def _shot_references(project, shot):
	characters = {character.id: character for character in project.characters}
	scenes = {scene.id: scene for scene in project.scenes}
	references = set(shot.references) | set(scenes[shot.scene_id].references)
	for character in shot.characters:
		references.update(characters[character].references)
	references.update(identifier for identifier in (shot.first_frame, shot.last_frame) if identifier)
	return references

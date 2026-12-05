"""Recipe lifecycle, authorization and recovery acceptance. 配方生命周期、授权与恢复验收。"""

import asyncio

import pytest

from axc_agent_engine.extensions.errors import StateConflictError
from axc_agent_engine.plugins.media.media_generation.host import GenerationRequest
from axc_agent_engine.plugins.media.media_workflow.host import (
	WORKFLOWS,
	MediaRecipe,
	MediaWorkflowPort,
	RecipeRevision,
	RecipeRun,
	RecipeStep,
	StepReceipt,
)
from tests.video_workstation.conftest import FixtureProvider
from tests.video_workstation.suite import open_media_suite


def recipe():
	return MediaRecipe(
		id="reuse",
		title="Trim and generate",
		inputs=("source", "output"),
		steps=(
			RecipeStep(
				id="trim",
				operation="render",
				arguments={
					"clips": [{"path": {"$input": "source"}, "duration": 0.4}],
					"output": {"$input": "output"},
					"width": 64,
					"height": 64,
					"fps": 10,
				},
			),
			RecipeStep(
				id="generate",
				operation="generate",
				arguments={
					"provider": "fixture",
					"model": "test",
					"kind": "video",
					"prompt": "blue",
					"references": [{"$step": "trim", "output": 0}],
				},
			),
		),
	)


async def test_recipe_keeps_version_and_recovers_original_generation(media_root):
	provider = FixtureProvider(media_root, uncertain=True)
	async with open_media_suite(media_root, provider=provider) as work:
		assert isinstance(work.host.capabilities.require(WORKFLOWS), MediaWorkflowPort)
		revision: RecipeRevision = work.workflow.save_recipe(recipe(), 0)
		run: RecipeRun = work.workflow.start(revision, {"source": "source.mp4", "output": "trim.mp4"})
		assert (await work.workflow.advance(run.id)).status == "ready"
		assert (await work.workflow.advance(run.id)).status == "awaiting_authorization"
		request = GenerationRequest.model_validate(work.workflow.pending_request(run.id))
		job = await work.generation.authorize(request)
		work.workflow.bind_job(run.id, job.id)
		work.workflow.save_recipe(recipe().model_copy(update={"title": "New version"}), 1)
		with pytest.raises(TimeoutError):
			await work.workflow.advance(run.id)
		assert provider.submissions == 1
	async with open_media_suite(media_root) as work:
		result = await work.workflow.advance(run.id)
		assert result.status == "succeeded" and result.recipe.number == 1
		assert result.jobs["generate"] == job.id and set(result.completed) == {"trim", "generate"}
		assert (media_root / "trim.mp4").exists()
		for receipt in result.completed.values():
			assert isinstance(receipt, StepReceipt)
			for path, digest in receipt.hashes.items():
				assert (await work.processor.probe(path)).sha256 == digest


async def test_local_lost_receipt_requires_exact_output_reconciliation(media_root):
	async with open_media_suite(media_root) as work:
		run = work.workflow.start(
			work.workflow.save_recipe(recipe(), 0), {"source": "source.mp4", "output": "trim.mp4"}
		)
		render = work.processor.render

		async def lose_receipt(spec):
			await render(spec)
			raise TimeoutError("Lost local receipt")

		work.processor.render = lose_receipt
		with pytest.raises(TimeoutError):
			await work.workflow.advance(run.id)
	async with open_media_suite(media_root) as work:
		with pytest.raises(StateConflictError, match="unknown"):
			await work.workflow.advance(run.id)
		with pytest.raises(ValueError, match="outputs"):
			await work.workflow.reconcile(run.id, ("source.mp4",))
		with pytest.raises(FileExistsError):
			await work.workflow.retry(run.id)
		assert (await work.workflow.reconcile(run.id, ("trim.mp4",))).status == "ready"
		assert (await work.workflow.advance(run.id)).status == "awaiting_authorization"


async def test_recipe_refuses_changed_completed_output_and_mismatched_authorization(media_root):
	async with open_media_suite(media_root) as work:
		run = work.workflow.start(
			work.workflow.save_recipe(recipe(), 0), {"source": "source.mp4", "output": "trim.mp4"}
		)
		await work.workflow.advance(run.id)
		original = (media_root / "trim.mp4").read_bytes()
		(media_root / "trim.mp4").write_bytes(original + b"changed")
		with pytest.raises(StateConflictError, match="output changed"):
			await work.workflow.advance(run.id)
		(media_root / "trim.mp4").write_bytes(original)
		await work.workflow.advance(run.id)
		job = await work.generation.authorize(
			GenerationRequest(provider="fixture", model="test", kind="video", prompt="blue")
		)
		with pytest.raises(ValueError, match="exact"):
			work.workflow.bind_job(run.id, job.id)
		assert (await work.workflow.cancel(run.id)).status == "cancelled"
		await work.generation.cancel(job.id)


async def test_workflow_cancellation_joins_owned_request(media_root):
	async with open_media_suite(media_root) as work:
		run = work.workflow.start(
			work.workflow.save_recipe(recipe(), 0), {"source": "source.mp4", "output": "trim.mp4"}
		)
		started, stopped = asyncio.Event(), asyncio.Event()

		async def blocked(spec):
			started.set()
			try:
				await asyncio.Event().wait()
			finally:
				stopped.set()

		work.processor.render = blocked
		request = asyncio.create_task(work.workflow.advance(run.id))
		await started.wait()
		assert (await work.workflow.cancel(run.id)).status == "cancelled"
		with pytest.raises(asyncio.CancelledError):
			await request
		assert stopped.is_set() and not (media_root / "trim.mp4").exists()


def test_recipe_rejects_cycles_missing_slots_and_duplicate_steps():
	with pytest.raises(ValueError, match="cycle"):
		MediaRecipe(
			id="cycle", title="Cycle", steps=(RecipeStep(id="a", operation="render", arguments={}, depends_on=("a",)),)
		)
	with pytest.raises(ValueError, match="input reference"):
		MediaRecipe(
			id="missing",
			title="Missing",
			steps=(RecipeStep(id="a", operation="thumbnail", arguments={"path": {"$input": "missing"}}),),
		)
	with pytest.raises(ValueError, match="Duplicate"):
		MediaRecipe(id="dup", title="Duplicate", steps=recipe().steps * 2)


async def test_retry_pins_per_caption_font_across_host_restart(media_root, media_font):
	arguments = dict(recipe().steps[0].arguments)
	arguments.update(
		subtitle_mode="burn",
		captions=[
			{"start": 0, "end": 0.4, "text": "Hi", "style": {"font_path": media_font, "font_size": 12, "margin": 2}}
		],
	)
	definition = recipe().model_copy(
		update={"steps": (RecipeStep(id="render", operation="render", arguments=arguments),)}
	)
	original = (media_root / media_font).read_bytes()
	async with open_media_suite(media_root) as work:
		run = work.workflow.start(
			work.workflow.save_recipe(definition, 0), {"source": "source.mp4", "output": "captioned.mp4"}
		)

		async def interrupted(spec):
			raise TimeoutError("Interrupted before rendering")

		work.processor.render = interrupted
		with pytest.raises(TimeoutError):
			await work.workflow.advance(run.id)
		assert work.workflow.read(run.id).status == "running"
	async with open_media_suite(media_root) as work:
		(media_root / media_font).write_bytes(original + b"changed")
		with pytest.raises(StateConflictError, match="inputs changed"):
			await work.workflow.retry(run.id)
		assert not (media_root / "captioned.mp4").exists()
		(media_root / media_font).write_bytes(original)
		finished = await work.workflow.retry(run.id)
		assert finished.status == "succeeded"
		output = await work.processor.probe("captioned.mp4")
		assert finished.completed["render"].hashes == {output.path: output.sha256}
		assert not work.processor._processes
	assert not tuple(media_root.glob(".render-*"))


async def test_pending_generation_keeps_reference_hash_across_host_restart(media_root):
	provider = FixtureProvider(media_root, running=True)
	definition = MediaRecipe(
		id="generation",
		title="Pinned generation",
		steps=(
			RecipeStep(
				id="generate",
				operation="generate",
				arguments={
					"provider": "fixture",
					"model": "test",
					"kind": "video",
					"prompt": "blue",
					"references": ["source.mp4"],
				},
			),
		),
	)
	original = (media_root / "source.mp4").read_bytes()
	async with open_media_suite(media_root, provider=provider) as work:
		run = work.workflow.start(work.workflow.save_recipe(definition, 0), {})
		await work.workflow.advance(run.id)
		job = await work.generation.authorize(GenerationRequest.model_validate(work.workflow.pending_request(run.id)))
		work.workflow.bind_job(run.id, job.id)
		assert (await work.workflow.advance(run.id)).status == "ready"
		assert provider.submissions == 1
	async with open_media_suite(media_root) as work:
		(media_root / "source.mp4").write_bytes(original + b"changed")
		with pytest.raises(StateConflictError, match="inputs changed"):
			await work.workflow.advance(run.id)
		assert work.generation.read(job.id).revision == 3
		(media_root / "source.mp4").write_bytes(original)
		receipt = work.generation.read(job.id).result.model_copy(update={"status": "succeeded"})
		(media_root / f"provider-{job.id}.json").write_text(receipt.model_dump_json())
		finished = await work.workflow.advance(run.id)
		assert finished.status == "succeeded" and finished.jobs == {"generate": job.id}
		assert (await work.processor.probe(receipt.outputs[0])).sha256 == finished.completed["generate"].hashes[
			receipt.outputs[0]
		]

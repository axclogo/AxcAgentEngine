"""Existing EO consumes media feedback without a new loop. 现有 EO 消费媒体反馈，不另建循环。"""

import json
from contextlib import asynccontextmanager

import pytest

from axc_agent_engine.host import (
	AcceptanceCheck,
	AgentModels,
	ExecutionPolicy,
	InMemoryTaskArtifactStore,
	PluginRegistry,
	PORPlugin,
	ReActPlugin,
	RequirementRef,
	RequirementRevision,
	SQLiteTaskStore,
	TaskContract,
	TaskResources,
	VerifierRegistry,
)
from axc_agent_engine.plugins.media.media_processing.host import PROCESSING
from axc_agent_engine.plugins.media.media_review.host import Finding, FindingLocation
from axc_agent_engine.plugins.video.video_production.host import PRODUCTION, PRODUCTION_RULE_SCHEMA, production_verifier
from tests.acceptance.test_evaluator_optimizer import task_context
from tests.acceptance.test_task_delivery import DeliveryModel, tool
from tests.video_workstation.conftest import open_workstation
from tests.video_workstation.test_production import asset_project, specification

OUTPUT_SCHEMA = {
	"type": "object",
	"properties": {"production_id": {"type": "string"}, "sha256": {"type": "string"}},
	"required": ["production_id", "sha256"],
	"additionalProperties": False,
}


@asynccontextmanager
async def eo_host(root, reviewer=None):
	store = SQLiteTaskStore(root / "eo.db")
	await store.initialize()
	verifiers = VerifierRegistry()
	resources = TaskResources("video", store, InMemoryTaskArtifactStore(), verifiers, max_concurrent=1)
	registry = PluginRegistry()
	registry.register_plugins((ReActPlugin, PORPlugin))
	async with open_workstation(root, reviewer=reviewer, registry=registry, task_resources=resources) as work:
		scope = work.host.capabilities.child()
		try:
			verifiers.register_verifier(
				"video",
				production_verifier(scope.require(PRODUCTION), scope.require(PROCESSING)),
				description="Verify immutable target and media evidence",
				rule_schema=PRODUCTION_RULE_SCHEMA,
			)
			yield work
		finally:
			await scope.close()


async def prepare_requirement(work):
	await work.host.tasks.requirements.create(
		RequirementRevision(
			scope_id="video",
			requirement_id="film",
			revision=1,
			source_text="Deliver the host-selected, independently reviewed film with its correct hash",
		)
	)


def contract(production_id, task_id="delivery", semantic=False):
	return TaskContract(
		scope_id="video",
		task_id=task_id,
		agent_name="director",
		objective="Deliver the approved film",
		requirements=(RequirementRef(requirement_id="film", revision=1),),
		output_schema=OUTPUT_SCHEMA,
		checks=(
			AcceptanceCheck(
				check_id="media",
				verifier_id="video",
				requirement_ids=("film",),
				rule={"production_id": production_id, "require_semantic": semantic},
			),
		),
		policy=ExecutionPolicy(max_attempts=2, max_result_submissions=1),
	)


async def load_model(work, root, responses, strategy="react"):
	config = root / "director.yaml"
	config.write_text(
		f"name: director\nplugins:\n  {strategy}: {{enabled: true"
		+ (", mode: auto" if strategy == "por" else "")
		+ "}\n"
	)
	await work.host.load_agent_template(config).instantiate(models=AgentModels(default=DeliveryModel(responses)))


def candidate(record, sha256=None):
	return tool(
		"submit_task_result",
		{
			"output": {"production_id": record.id, "sha256": record.media.sha256 if sha256 is None else sha256},
			"completed_requirements": ["film"],
		},
	)


@pytest.mark.parametrize("strategy", ["react", "por"])
async def test_eo_reads_persisted_verifier_feedback_under_fixed_contract(media_root, strategy):
	async with eo_host(media_root) as work:
		work.projects.save(await asset_project(work), 0)
		record = await work.production.advance(work.production.prepare(specification()).id)
		await prepare_requirement(work)
		await load_model(work, media_root, [candidate(record, "0" * 64)], strategy)
		original = contract(record.id)
		await work.host.tasks.submit_task(original, "delivery")
		first = await work.host.tasks.execute_task("delivery")
		assert first.status == "ready" and len(first.attempts) == 1
		assert not first.attempts[0].verifications[0].passed
	async with eo_host(media_root) as work:

		def correct(messages):
			context = task_context(messages)
			feedback = context["evaluation_feedback"][-1]
			detail = json.loads(feedback["verifications"][0]["detail"])
			assert detail["failed_checks"] == ["candidate"] and detail["review"]["passed"]
			assert context["contract"]["checks"][0]["rule"]["production_id"] == record.id
			assert detail["timeline"][0]["asset_id"] == "source"
			assert feedback["candidate"]["output"]["sha256"] == "0" * 64
			return candidate(record, detail["actual"]["sha256"])

		await load_model(work, media_root, [correct], strategy)
		second = await work.host.tasks.wait_task("delivery")
		assert second.status == "accepted" and len(second.attempts) == 2
		assert second.contract == original and second.attempts[0] == first.attempts[0]
		assert second.attempts[1].verifications[0].passed


class LocatedReviewer:
	async def review(self, media, brief):
		if media.path.endswith("film.mp4"):
			return (
				Finding(
					code="subtitle.subject",
					message="Subtitle covers subject",
					expected="clear subject",
					actual="occlusion",
					location=FindingLocation(component="subtitle", start=0.1, end=0.2, track_index=1),
					evidence=("frame-001.png",),
				),
			)
		return ()


async def test_rejected_evidence_survives_eo_and_target_change_requires_new_host_contract(media_root):
	async with eo_host(media_root, LocatedReviewer()) as work:
		await work.processor.thumbnail("source.mp4", "frame-001.png", 0.1)
		project = await asset_project(work)
		work.projects.save(project, 0)
		old = await work.production.advance(work.production.prepare(specification(semantic_review=True)).id)
		assert old.status == "rejected"
		work.projects.save(project.model_copy(update={"title": "Corrected revision"}), 1)
		spec = specification(semantic_review=True).model_copy(update={"project_revision": 2, "output": "revised.mp4"})
		new = await work.production.advance(work.production.prepare(spec).id)
		assert new.status == "ready" and new.id != old.id
		await prepare_requirement(work)

		def wrong_target(messages):
			feedback = task_context(messages)["evaluation_feedback"][-1]
			detail = json.loads(feedback["verifications"][0]["detail"])
			finding = detail["review"]["findings"][0]
			assert finding["location"]["component"] == "subtitle" and finding["location"]["start"] == 0.1
			assert finding["evidence"] == ["frame-001.png"] and detail["timeline"][0]["asset_id"] == "source"
			return candidate(new)

		await load_model(work, media_root, [candidate(old), wrong_target, candidate(new)])
		original = contract(old.id, semantic=True)
		await work.host.tasks.submit_task(original, "old")
		failed = await work.host.tasks.wait_task("delivery")
		assert failed.status == "failed" and failed.contract == original
		assert work.production.read(old.id) == old
		await work.host.tasks.submit_task(contract(new.id, "successor", True), "new")
		accepted = await work.host.tasks.wait_task("successor")
		assert accepted.status == "accepted" and (media_root / "film.mp4").exists()
		assert (media_root / "revised.mp4").exists()


async def test_revision_reuses_generation_job_without_reopening_rejected_production(media_root):
	from axc_agent_engine.plugins.media.media_generation.host import GenerationRequest
	from tests.video_workstation.test_production import storyboard

	async with open_workstation(media_root, reviewer=LocatedReviewer()) as work:
		await work.processor.thumbnail("source.mp4", "frame-001.png", 0.1)
		project = storyboard()
		work.projects.save(project, 0)
		job = await work.generation.authorize(
			GenerationRequest(provider="fixture", model="test", kind="video", prompt="blue")
		)
		spec = specification(jobs={"shot": job.id}, semantic_review=True)
		old = await work.production.advance(work.production.prepare(spec).id)
		assert old.status == "rejected" and work.provider.submissions == 1
		shot = project.shots[0].model_copy(update={"duration": 0.3})
		work.projects.save(project.model_copy(update={"shots": (shot,)}), 1)
		revised = spec.model_copy(update={"project_revision": 2, "output": "revised.mp4"})
		new = await work.production.advance(work.production.prepare(revised).id)
		assert new.status == "ready" and new.spec.jobs == old.spec.jobs
		assert work.provider.submissions == 1 and new.id != old.id
		assert work.production.read(old.id) == old
		assert work.projects.read("film", 1).project.shots[0].duration == 0.4
		assert (media_root / "film.mp4").exists() and (media_root / "revised.mp4").exists()

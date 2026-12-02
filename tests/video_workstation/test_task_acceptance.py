"""Actual task runtime accepts only independently verified media. 真实任务运行时只接受独立核实的媒体。"""

import json

import pytest

from axc_agent_engine.host import (
	AcceptanceCheck,
	AgentModels,
	ExecutionPolicy,
	InMemoryTaskArtifactStore,
	PluginRegistry,
	ReActPlugin,
	RequirementRef,
	RequirementRevision,
	SQLiteTaskStore,
	TaskContract,
	TaskResources,
	VerifierRegistry,
	create_host,
	task_runtime_plugin,
)
from axc_agent_engine.plugins.media.media_processing.host import PROCESSING
from axc_agent_engine.plugins.video.video_production.host import PRODUCTION, PRODUCTION_RULE_SCHEMA, production_verifier
from axc_agent_engine.plugins.video.video_project.host import Clip
from tests.docs.models import ScriptedModel, tool
from tests.video_workstation.conftest import open_workstation
from tests.video_workstation.test_production import asset_project, specification


async def submit_delivery(work, record, schema):
	tasks = work.host.tasks
	await tasks.requirements.create(
		RequirementRevision(
			scope_id="video",
			requirement_id="film",
			revision=1,
			source_text="Deliver the approved production with matching file hash",
		)
	)
	contract = TaskContract(
		scope_id="video",
		task_id="deliver",
		agent_name="director",
		objective="Deliver film",
		requirements=(RequirementRef(requirement_id="film", revision=1),),
		output_schema=schema,
		checks=(
			AcceptanceCheck(
				check_id="media",
				verifier_id="video",
				requirement_ids=("film",),
				rule={"production_id": record.id, "require_semantic": False},
			),
		),
		policy=ExecutionPolicy(max_result_submissions=1),
	)
	await tasks.submit_task(contract, "deliver")
	return await tasks.execute_task("deliver")


@pytest.mark.parametrize("changed,cuts", [(False, 1), (True, 1), (False, 10), (True, 10)])
async def test_task_acceptance_checks_actual_output_and_survives_store_reopen(media_root, changed, cuts):
	store = SQLiteTaskStore(media_root / "tasks.db")
	await store.initialize()
	verifiers = VerifierRegistry()
	resources = TaskResources("video", store, InMemoryTaskArtifactStore(), verifiers, max_concurrent=1)
	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	async with open_workstation(media_root, registry=registry, task_resources=resources) as work:
		await save_acceptance_project(work, cuts)
		record = await work.production.advance(work.production.prepare(specification()).id)
		scope = work.host.capabilities.child()
		try:
			verifiers.register_verifier(
				"video",
				production_verifier(scope.require(PRODUCTION), scope.require(PROCESSING)),
				description="Verify pinned video production and current media hash",
				rule_schema=PRODUCTION_RULE_SCHEMA,
			)
			config = media_root / "director.yaml"
			config.write_text("name: director\nplugins:\n  react: {enabled: true}\n")
			output = {"production_id": record.id, "sha256": record.media.sha256}
			model = ScriptedModel(
				[[tool("submit_task_result", {"output": output, "completed_requirements": ["film"]})]]
			)
			await work.host.load_agent_template(config).instantiate(models=AgentModels(default=model))
			if changed:
				with (media_root / "film.mp4").open("ab") as target:
					target.write(b"changed after review")
			schema = {
				"type": "object",
				"properties": {key: {"type": "string"} for key in output},
				"required": list(output),
				"additionalProperties": False,
			}
			result = await submit_delivery(work, record, schema)
			assert result.status == ("failed" if changed else "accepted")
			check = result.attempts[-1].verifications[0]
			assert check.passed is not changed and json.loads(check.detail)["production_id"] == record.id
			assert_timeline_evidence(check, record, cuts)
		finally:
			await scope.close()
	await assert_reopened(media_root, result.status, check)


async def save_acceptance_project(work, cuts):
	project = await asset_project(work)
	if cuts > 1:
		project = project.model_copy(update={"timeline": (Clip(asset_id="source", duration=0.14),) * cuts})
	work.projects.save(project, 0)


def assert_timeline_evidence(check, record, cuts):
	evidence = json.loads(check.detail)
	assert evidence["input_hashes"] == record.input_hashes
	assert evidence["timeline"][-1]["end"] == pytest.approx(1.4 if cuts > 1 else 0.4)
	assert evidence["timeline"][0]["source"]["duration"] == (0.14 if cuts > 1 else 0.4)


async def assert_reopened(root, status, check):
	reopened = create_host(
		runtime_plugins=(
			task_runtime_plugin(
				TaskResources(
					"video",
					SQLiteTaskStore(root / "tasks.db"),
					InMemoryTaskArtifactStore(),
					VerifierRegistry(),
					max_concurrent=1,
				)
			),
		)
	)
	try:
		persisted = await reopened.tasks.get_task("deliver")
		assert persisted.status == status and persisted.attempts[-1].verifications[0] == check
	finally:
		await reopened.close()

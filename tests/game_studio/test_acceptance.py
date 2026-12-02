"""Actual task acceptance with injected native execution ports. 注入原生执行端口验证真实任务验收流程。"""

import asyncio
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
from axc_agent_engine.plugins.game.godot.host import (
	GODOT,
	GODOT_RULE_SCHEMA,
	GodotStep,
	GodotTest,
	godot_plugin,
	godot_verifier,
)
from axc_agent_engine.plugins.general.development.app_project.host import (
	PROJECTS,
	CommitRequest,
	SQLiteSourceStore,
	project_plugin,
)
from axc_agent_engine.plugins.general.development.app_runtime.host import runtime_plugin
from tests.docs.models import ScriptedModel, tool
from tests.game_studio.offline_fixtures import FixtureCommands, MemoryProcesses


@pytest.mark.parametrize("quality,changed", [(True, False), (False, False), (True, True)])
async def test_fixed_contract_independent_verifier_and_persistence(
	tmp_path, godot_project, monkeypatch, quality, changed
):
	async def forbidden(*args, **kwargs):
		raise AssertionError("Offline task acceptance cannot launch applications")

	monkeypatch.setattr(asyncio, "create_subprocess_exec", forbidden)
	sources = SQLiteSourceStore(tmp_path / "sources")
	revision = sources.commit(
		CommitRequest(
			project_id="game",
			directory=str(godot_project),
			files=tuple(file.name for file in godot_project.iterdir()),
			expected_revision=0,
			engine="godot4",
		)
	)
	commands = FixtureCommands()
	commands.passed = quality
	binary = tmp_path / "native-port"
	binary.write_text("not executed")
	verifiers = VerifierRegistry()
	store = SQLiteTaskStore(tmp_path / "tasks.db")
	await store.initialize()
	resources = TaskResources("games", store, InMemoryTaskArtifactStore(), verifiers, max_concurrent=1)
	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	host = create_host(
		plugin_registry=registry,
		runtime_plugins=(
			task_runtime_plugin(resources),
			project_plugin(sources),
			runtime_plugin(tmp_path / "runtime", MemoryProcesses(), commands),
			godot_plugin(str(binary), tmp_path / "evidence"),
		),
	)
	scope = host.capabilities.child()
	try:
		verifiers.register_verifier(
			"native",
			godot_verifier(scope.require(GODOT), scope.require(PROJECTS)),
			description="Verify fixed source and rerun native checks",
			rule_schema=GODOT_RULE_SCHEMA,
		)
		await prepare_agent(host, tmp_path, revision)
		if changed:
			(godot_project / "main.gd").write_text("changed")
		record = await submit_game_task(host, godot_project)
		assert record.status == ("accepted" if quality and not changed else "failed")
		evidence = json.loads(record.attempts[-1].verifications[0].detail)
		assert evidence["checks"]["source"] is not changed
	finally:
		await scope.close()
		await host.close()
		sources.close()
	reopened = create_host(
		runtime_plugins=(
			task_runtime_plugin(
				TaskResources(
					"games",
					SQLiteTaskStore(tmp_path / "tasks.db"),
					InMemoryTaskArtifactStore(),
					VerifierRegistry(),
					max_concurrent=1,
				)
			),
		)
	)
	try:
		assert (await reopened.tasks.get_task("deliver")).status == record.status
	finally:
		await reopened.close()


async def prepare_agent(host, root, revision):
	config = root / "agent.yaml"
	config.write_text("name: maker\nplugins:\n  react: {enabled: true}\n")
	output = {"project_id": revision.project_id, "revision": revision.number, "source_digest": revision.digest}
	model = ScriptedModel([[tool("submit_task_result", {"output": output, "completed_requirements": ["playable"]})]])
	await host.load_agent_template(config).instantiate(models=AgentModels(default=model))


async def submit_game_task(host, project):
	await host.tasks.requirements.create(
		RequirementRevision(
			scope_id="games",
			requirement_id="playable",
			revision=1,
			source_text="The pinned game must increment score when accepting input",
		)
	)
	plan = GodotTest(
		directory=str(project),
		steps=(GodotStep(kind="action", name="ui_accept"), GodotStep(kind="assert", property="score", value=1)),
	)
	contract = TaskContract(
		scope_id="games",
		task_id="deliver",
		agent_name="maker",
		objective="Deliver playable game",
		requirements=(RequirementRef(requirement_id="playable", revision=1),),
		output_schema={"type": "object"},
		checks=(
			AcceptanceCheck(
				check_id="gameplay",
				verifier_id="native",
				requirement_ids=("playable",),
				rule={"project_id": "game", "revision": 1, "test": plan.model_dump(mode="json")},
			),
		),
		policy=ExecutionPolicy(max_result_submissions=1),
	)
	await host.tasks.submit_task(contract, "deliver")
	return await host.tasks.execute_task("deliver")

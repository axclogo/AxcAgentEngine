"""Fixed browser checks are rerun by task acceptance. 任务验收重新执行固定浏览器检查。"""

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
from axc_agent_engine.plugins.general.testing.interaction_test.host import (
	INTERACTION,
	INTERACTION_RULE_SCHEMA,
	Assertion,
	Interaction,
	SessionSpec,
	interaction_plugin,
	interaction_verifier,
)
from axc_agent_engine.plugins.general.testing.interaction_test.host import TestPlan as InteractionPlan
from axc_agent_engine.plugins.general.testing.interaction_test.host import TestStep as InteractionStep
from tests.docs.models import ScriptedModel, tool
from tests.game_studio.offline_fixtures import MemoryInteraction


async def submit(host, root, expected):
	config = root / "agent.yaml"
	config.write_text("name: maker\nplugins:\n  react: {enabled: true}\n")
	model = ScriptedModel(
		[
			[
				tool(
					"submit_task_result",
					{
						"output": {"source_digest": "pinned"},
						"completed_requirements": ["play"],
					},
				)
			]
		]
	)
	await host.load_agent_template(config).instantiate(models=AgentModels(default=model))
	await host.tasks.requirements.create(
		RequirementRevision(
			scope_id="web",
			requirement_id="play",
			revision=1,
			source_text="One click increments the score",
		)
	)
	plan = InteractionPlan(
		source_digest="pinned",
		session=SessionSpec(url="http://fixture.invalid"),
		steps=(
			InteractionStep(
				action=Interaction(kind="click"),
				checks=(Assertion(kind="state_equals", path=("score",), expected=expected),),
			),
		),
	)
	contract = TaskContract(
		scope_id="web",
		task_id="deliver",
		agent_name="maker",
		objective="Verify fixed source",
		requirements=(RequirementRef(requirement_id="play", revision=1),),
		output_schema={"type": "object"},
		checks=(
			AcceptanceCheck(
				check_id="play", verifier_id="browser", requirement_ids=("play",), rule=plan.model_dump(mode="json")
			),
		),
		policy=ExecutionPolicy(max_result_submissions=1),
	)
	await host.tasks.submit_task(contract, "deliver")
	return await host.tasks.execute_task("deliver")


@pytest.mark.parametrize("digest,expected", [("pinned", 1), ("pinned", 99), ("changed", 1)])
async def test_host_attestation_and_quality_gate_task_acceptance(tmp_path, digest, expected):
	store, verifiers = SQLiteTaskStore(tmp_path / "tasks.db"), VerifierRegistry()
	await store.initialize()
	driver = MemoryInteraction()
	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	host = create_host(
		plugin_registry=registry,
		runtime_plugins=(
			task_runtime_plugin(TaskResources("web", store, InMemoryTaskArtifactStore(), verifiers, max_concurrent=1)),
			interaction_plugin(driver, tmp_path / "evidence"),
		),
	)
	scope = host.capabilities.child()
	try:
		verifiers.register_verifier(
			"browser",
			interaction_verifier(scope.require(INTERACTION), lambda: digest),
			description="Rerun fixed interaction against host-attested source",
			rule_schema=INTERACTION_RULE_SCHEMA,
		)
		record = await submit(host, tmp_path, expected)
		assert record.status == ("accepted" if digest == "pinned" and expected == 1 else "failed")
		evidence = json.loads(record.attempts[-1].verifications[0].detail)
		assert evidence["checks"]["source_before"] == (digest == "pinned")
		assert len(driver.sessions) == (1 if digest == "pinned" else 0)
		assert all(session.closed for session in driver.sessions)
	finally:
		await scope.close()
		await host.close()

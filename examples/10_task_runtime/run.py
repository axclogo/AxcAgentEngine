"""Submit an Agent candidate to independent acceptance. 提交 Agent 候选并独立验收。"""

import asyncio
import tempfile
from pathlib import Path

from axc_agent_engine.host import (
	AcceptanceCheck,
	AgentModels,
	FileTaskArtifactStore,
	PluginRegistry,
	ReActPlugin,
	RequirementRef,
	RequirementRevision,
	SQLiteTaskStore,
	TaskContract,
	TaskResources,
	TaskStatus,
	VerificationInput,
	VerificationRecord,
	VerifierRegistry,
	create_host,
	result_hash,
	task_runtime_plugin,
)
from examples.model_host import model_from_environment


def contract() -> TaskContract:
	return TaskContract(
		scope_id="demo",
		task_id="sum-task",
		agent_name="arithmetic",
		objective="Calculate 2 + 3 and submit the result.",
		requirements=(RequirementRef(requirement_id="sum", revision=1),),
		output_schema={"type": "integer"},
		checks=(AcceptanceCheck(check_id="sum-check", verifier_id="sum_verifier", requirement_ids=("sum",)),),
	)


async def verify_sum(request: VerificationInput) -> VerificationRecord:
	result = request.record.attempts[-1].result
	return VerificationRecord(
		check_id=request.check.check_id,
		verifier_id=request.check.verifier_id,
		contract_hash=request.record.contract.digest,
		result_hash=result_hash(result),
		passed=result.output == 5,
		detail="Independent expected-value comparison: 2 + 3 = 5",
	)


async def execute(models: AgentModels, directory: Path):
	store = SQLiteTaskStore(directory / "tasks.sqlite")
	await store.initialize()
	verifiers = VerifierRegistry()
	verifiers.register_verifier(
		"sum_verifier",
		verify_sum,
		description="Check exact integer 5",
		rule_schema={"type": "object"},
	)
	registry = PluginRegistry()
	registry.register_plugin(ReActPlugin)
	resources = TaskResources("demo", store, FileTaskArtifactStore(directory), verifiers)
	host = create_host(plugin_registry=registry, runtime_plugins=(task_runtime_plugin(resources),))
	try:
		await host.load_agent_template(str(Path(__file__).with_name("agent.yaml"))).instantiate(models=models)
		await host.tasks.requirements.create(
			RequirementRevision(scope_id="demo", requirement_id="sum", revision=1, source_text="2 + 3 must equal 5"),
		)
		await host.tasks.submit_task(contract(), "logical-request-1")
		result = await host.tasks.execute_task("sum-task")
		if result.status != TaskStatus.ACCEPTED:
			raise RuntimeError(f"Independent acceptance failed: {result.status}")
		print(result.status.value)
		return result
	finally:
		await host.close()


async def main(models: AgentModels | None = None):
	owned_model = models is None
	models = model_from_environment() if models is None else models
	try:
		with tempfile.TemporaryDirectory() as directory:
			return await execute(models, Path(directory))
	finally:
		if owned_model:
			await models.default.close()


if __name__ == "__main__":
	asyncio.run(main())

"""Verify an immutable patch without modifying the source checkout. 验证不可变补丁且不修改源工作树。"""

import asyncio
import subprocess
import tempfile
from pathlib import Path

from axc_agent_engine.host import (
	AcceptanceCheck,
	AgentModels,
	BuiltinToolsPlugin,
	FileTaskArtifactStore,
	GitWorktreeProvider,
	InMemoryTaskStore,
	PluginRegistry,
	ReActPlugin,
	RequirementRef,
	RequirementRevision,
	TaskContract,
	TaskResources,
	TaskStatus,
	VerificationInput,
	VerificationRecord,
	VerifierRegistry,
	WorkspaceSpec,
	create_host,
	result_hash,
	task_runtime_plugin,
)
from examples.model_host import model_from_environment


def git(repository: Path, *arguments: str) -> str:
	return subprocess.run(
		[
			"git",
			"-c",
			"core.hooksPath=/dev/null",
			"-c",
			"user.name=Demo",
			"-c",
			"user.email=demo@example.invalid",
			"-C",
			str(repository),
			*arguments,
		],
		check=True,
		capture_output=True,
		text=True,
	).stdout.strip()


def prepare_repository(directory: Path):
	repository, worktrees = directory / "source", directory / "worktrees"
	repository.mkdir()
	worktrees.mkdir()
	(repository / "src").mkdir()
	(repository / "src/result.txt").write_text("pending\n")
	git(repository, "init")
	git(repository, "add", ".")
	git(repository, "commit", "--no-gpg-sign", "-m", "Example input")
	return repository, GitWorktreeProvider(repository, worktrees), git(repository, "rev-parse", "HEAD")


async def verify_patch(request: VerificationInput) -> VerificationRecord:
	result = request.record.attempts[-1].result
	patch = await request.artifacts.read(result.artifacts[-1])
	return VerificationRecord(
		check_id=request.check.check_id,
		verifier_id=request.check.verifier_id,
		contract_hash=request.record.contract.digest,
		result_hash=result_hash(result),
		passed=b"+verified edit\n" in patch and b"src/result.txt" in patch,
		detail="Independent inspection of the exported patch, not the model's success claim",
	)


def contract(base: str) -> TaskContract:
	return TaskContract(
		scope_id="demo",
		task_id="edit",
		agent_name="workspace-editor",
		objective="Write exactly verified edit followed by a newline to src/result.txt, then submit the result.",
		requirements=(RequirementRef(requirement_id="edit", revision=1),),
		output_schema={"type": "string"},
		workspace=WorkspaceSpec(base_revision=base, allowed_paths=("src",)),
		checks=(AcceptanceCheck(check_id="patch", verifier_id="patch", requirement_ids=("edit",)),),
	)


async def execute(models: AgentModels, directory: Path):
	repository, workspaces, base = await asyncio.to_thread(prepare_repository, directory)
	verifiers = VerifierRegistry()
	verifiers.register_verifier(
		"patch", verify_patch, description="Check the exported edit", rule_schema={"type": "object"}
	)
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, BuiltinToolsPlugin])
	resources = TaskResources(
		"demo", InMemoryTaskStore(), FileTaskArtifactStore(directory), verifiers, workspaces=workspaces
	)
	host = create_host(plugin_registry=registry, runtime_plugins=(task_runtime_plugin(resources),))
	try:
		await host.load_agent_template(str(Path(__file__).with_name("agent.yaml"))).instantiate(models=models)
		await host.tasks.requirements.create(
			RequirementRevision(
				scope_id="demo",
				requirement_id="edit",
				revision=1,
				source_text="src/result.txt must contain verified edit and newline",
			)
		)
		await host.tasks.submit_task(contract(base), "edit-once")
		record = await host.tasks.execute_task("edit")
		if record.status != TaskStatus.ACCEPTED:
			raise RuntimeError(f"Exported patch failed acceptance: {record.status}")
		patch = await resources.artifacts.read(record.attempts[-1].result.artifacts[-1])
		await host.tasks.release_workspace("edit", attempt_id=record.attempts[-1].attempt_id)
		assert (repository / "src/result.txt").read_text() == "pending\n"
		print(record.status.value, patch.decode())
		return record, patch
	finally:
		await host.close()


async def main(models: AgentModels | None = None):
	owned_model = models is None
	models = model_from_environment() if models is None else models
	try:
		with tempfile.TemporaryDirectory(prefix="axc-workspace-") as directory:
			return await execute(models, Path(directory))
	finally:
		if owned_model:
			await models.default.close()


if __name__ == "__main__":
	asyncio.run(main())

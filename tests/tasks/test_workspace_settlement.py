"""Workspace evidence and durable cleanup through actual execution. 真实执行中的工作区证据与持久回收。"""

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from axc_agent_engine.adapters.storage.git_workspaces import GitWorktreeProvider
from axc_agent_engine.bundles.builtin import BuiltinToolsPlugin, ReActPlugin
from axc_agent_engine.extensions.commands import CommandResult
from axc_agent_engine.extensions.errors import InvalidArgumentError, MissingServiceError
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.host import TaskHostActionRequiredError
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
from axc_agent_engine.plugins.runtime.task_runtime.contracts import TASKS
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import current_binding
from axc_agent_engine.plugins.runtime.task_runtime.domain.execution import AgentTaskExecutor
from axc_agent_engine.plugins.runtime.task_runtime.domain.runtime import TaskRuntime
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError
from axc_agent_engine.plugins.runtime.task_runtime.models import EffectResolution, ExecutionPolicy
from axc_agent_engine.plugins.runtime.task_runtime.plugin import task_runtime_plugin
from tests.engine.test_engine_task_lifecycle import SequenceLLMProvider, _response
from tests.host import host_engine
from tests.task_fixtures import candidate_response, contract
from tests.tasks.test_runtime import resources, response
from tests.tasks.test_workspaces import workspace_setup as workspace_fixture

workspace_setup = workspace_fixture


class ConfinedExecutor:
	async def run(self, spec):
		Path(spec.cwd, "src/main.txt").write_text("command edit\n")
		return CommandResult(0, "done")


async def engine_for(service, provider, tmp_path, calls):
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, BuiltinToolsPlugin])
	engine = host_engine(
		runtime_plugins=(task_runtime_plugin(replace(resources(service.store), workspaces=provider)),),
		plugin_registry=registry,
	)
	path = tmp_path / "worker.yaml"
	path.write_text("""name: worker
runtime:
  allowed_capabilities: [file_write, shell]
plugins:
  react:
    enabled: true
  builtin_tools:
    enabled: true
    load: [file_write, file_edit, file_append, shell]
""")
	model = SequenceLLMProvider(calls)
	await engine.load_agent_template(str(path)).instantiate(models=AgentModels(default=model))
	return engine


def tool_call(name, arguments):
	return _response(tool_calls=[{"id": "write", "function": {"name": name, "arguments": json.dumps(arguments)}}])


@pytest.mark.parametrize(
	"name,args",
	[
		("file_write", {"path": "src/main.txt", "content": "after\n"}),
		("file_edit", {"path": "src/main.txt", "old_string": "before", "new_string": "after"}),
		("file_append", {"path": "src/main.txt", "content": "after\n"}),
	],
)
async def test_rejected_file_edits_retry_in_new_worktree_and_keep_patches(
	service, workspace_setup, tmp_path, name, args
):
	repository, provider, spec = workspace_setup
	engine = await engine_for(service, provider, tmp_path, [tool_call(name, args), candidate_response(response(2))] * 2)
	try:
		await engine.capabilities.require(TASKS).submit_task(
			contract(workspace=spec, policy=ExecutionPolicy(max_attempts=2)), "root"
		)
		first = await engine.capabilities.require(TASKS).execute_task("task")
		assert first.status == "ready"
		second = await engine.capabilities.require(TASKS).execute_task("task")
		assert second.status == "failed"
		assert len({a.workspace.root for a in second.attempts}) == 2
		for attempt in second.attempts:
			assert not attempt.reconciliation_required
			assert attempt.effects[0].boundary == "workspace"
			assert attempt.effects[0].partial_result["metadata"]["workspace_effect"]["path"] == "src/main.txt"
			assert attempt.workspace.patch in attempt.result.artifacts
			patch = await engine.capabilities.require(TASKS).resources.artifacts.read(attempt.workspace.patch)
			assert b"+after" in patch
			assert not attempt.verifications[0].passed
			assert (
				await engine.capabilities.require(TASKS).release_workspace("task", attempt_id=attempt.attempt_id)
			).release_status == "released"
			assert not Path(attempt.workspace.root).exists()
			assert await engine.capabilities.require(TASKS).resources.artifacts.read(attempt.workspace.patch) == patch
		assert (repository / "src/main.txt").read_text() == "before\n"
	finally:
		await engine.close()


@pytest.mark.parametrize("contained", [False, True])
async def test_commands_require_host_containment_declaration(service, workspace_setup, tmp_path, contained):
	repository, _, spec = workspace_setup
	provider = GitWorktreeProvider(
		repository, tmp_path / "worktrees", lambda *_: ConfinedExecutor(), contains_effects=contained
	)
	calls = [
		tool_call("file_write", {"path": "src/main.txt", "content": "file edit\n"}),
		tool_call("shell", {"command": "echo fixture"}),
		candidate_response(response(2)),
	]
	engine = await engine_for(service, provider, tmp_path, calls)
	try:
		await engine.capabilities.require(TASKS).submit_task(
			contract(workspace=spec, policy=ExecutionPolicy(max_attempts=2)), "root"
		)
		record = await engine.capabilities.require(TASKS).execute_task("task")
		assert record.status == ("ready" if contained else "blocked")
		attempt = record.attempts[-1]
		assert [e.boundary for e in attempt.effects] == ["workspace", "workspace" if contained else "external"]
		assert attempt.workspace.contains_effects is contained
		if not contained:
			with pytest.raises(TaskHostActionRequiredError, match="unreconciled"):
				await engine.capabilities.require(TASKS).release_workspace("task", attempt_id=attempt.attempt_id)
			await engine.capabilities.require(TASKS).reconcile_effects(
				"task", expected_version=record.state_version, resolution=EffectResolution.STOP_WITH_KNOWN_EFFECTS
			)
		await engine.capabilities.require(TASKS).release_workspace("task", attempt_id=attempt.attempt_id)
	finally:
		await engine.close()


async def test_restart_releases_from_durable_record_and_rejects_duplicate(service, workspace_setup, tmp_path):
	from axc_agent_engine.adapters.storage.sqlite_tasks import SQLiteTaskStore

	_, provider, spec = workspace_setup
	engine = await engine_for(service, provider, tmp_path, [candidate_response(response())])
	await engine.capabilities.require(TASKS).submit_task(contract(workspace=spec), "root")
	record = await engine.capabilities.require(TASKS).execute_task("task")
	await engine.close()
	store = service.store
	if isinstance(store, SQLiteTaskStore):
		store = SQLiteTaskStore(tmp_path / "tasks.sqlite")
		await store.initialize()
	runtime = TaskRuntime(replace(resources(store), workspaces=provider), AgentTaskExecutor(lambda _: None))
	attempt = record.attempts[-1]
	try:
		result = await runtime.release_workspace("task", attempt_id=attempt.attempt_id)
		assert result.release_status == "released"
		assert not Path(attempt.workspace.root).exists()
		assert (await runtime.get_task("task")).attempts[-1].workspace.patch == attempt.workspace.patch
		with pytest.raises(TaskError, match="released"):
			await runtime.release_workspace("task", attempt_id=attempt.attempt_id)
		with pytest.raises(TaskError, match="no attempt"):
			await runtime.release_workspace("task", attempt_id="wrong")
	finally:
		await runtime.close()


async def test_release_rejects_active_attempt_and_other_scope(service, workspace_setup, tmp_path):
	_, provider, spec = workspace_setup
	entered, proceed = asyncio.Event(), asyncio.Event()
	engine = await engine_for(service, provider, tmp_path, [candidate_response(response())])
	original = engine.capabilities.require(TASKS)._executor.execute

	async def pause(execution):
		entered.set()
		await proceed.wait()
		return await original(execution)

	engine.capabilities.require(TASKS)._executor.execute = pause
	await engine.capabilities.require(TASKS).submit_task(contract(workspace=spec), "root")
	operation = asyncio.create_task(engine.capabilities.require(TASKS).execute_task("task"))
	await entered.wait()
	attempt = (await engine.capabilities.require(TASKS).get_task("task")).attempts[-1]
	other = TaskRuntime(replace(resources(service.store), workspaces=provider), AgentTaskExecutor(lambda _: None))
	try:
		for runtime in (engine.capabilities.require(TASKS), other):
			with pytest.raises(TaskError, match="executing"):
				await runtime.release_workspace("task", attempt_id=attempt.attempt_id)
		foreign = TaskRuntime(replace(other.resources, scope_id="other"), AgentTaskExecutor(lambda _: None))
		with pytest.raises(TaskError, match="Missing task"):
			await foreign.release_workspace("task", attempt_id=attempt.attempt_id)
		await foreign.close()
	finally:
		proceed.set()
		await operation
		await other.close()
		await engine.capabilities.require(TASKS).release_workspace("task", attempt_id=attempt.attempt_id)
		await engine.close()


async def test_unknown_file_write_cannot_be_released_or_retried(service, workspace_setup, tmp_path):
	_, provider, spec = workspace_setup
	engine = await engine_for(service, provider, tmp_path, [_response("No supported reconciliation conclusion")])

	async def disconnected(execution):
		binding = current_binding()
		await binding.begin_write("file_write", {"path": "src/main.txt"})
		Path(binding.workspace.root, "src/main.txt").write_text("unknown\n")
		raise OSError("write disconnected")

	engine.capabilities.require(TASKS)._executor.execute = disconnected
	await engine.capabilities.require(TASKS).submit_task(contract(workspace=spec), "root")
	try:
		with pytest.raises(OSError, match="disconnected"):
			await engine.capabilities.require(TASKS).execute_task("task")
		record = await engine.capabilities.require(TASKS).get_task("task")
		assert record.status == "blocked"
		assert record.reconciliation_runs[0].status == "no_conclusion"
		with pytest.raises(TaskHostActionRequiredError, match="unreconciled"):
			await engine.capabilities.require(TASKS).release_workspace(
				"task", attempt_id=record.attempts[-1].attempt_id
			)
		await engine.capabilities.require(TASKS).reconcile_effects(
			"task", expected_version=record.state_version, resolution=EffectResolution.STOP_WITH_KNOWN_EFFECTS
		)
		await engine.capabilities.require(TASKS).release_workspace("task", attempt_id=record.attempts[-1].attempt_id)
	finally:
		await engine.close()


async def test_release_reservation_prevents_concurrent_cleanup_and_preserves_failure(
	service, workspace_setup, tmp_path
):
	_, provider, spec = workspace_setup
	engine = await engine_for(service, provider, tmp_path, [candidate_response(response())])
	await engine.capabilities.require(TASKS).submit_task(contract(workspace=spec), "root")
	record = await engine.capabilities.require(TASKS).execute_task("task")
	attempt = record.attempts[-1]
	entered, proceed = asyncio.Event(), asyncio.Event()

	async def fail_release(handle):
		assert handle.lease.attempt_id == attempt.attempt_id
		assert handle.allowed_paths == attempt.workspace.allowed_paths
		assert handle.command_executor is None
		entered.set()
		await proceed.wait()
		raise OSError("cleanup unavailable")

	other = TaskRuntime(
		replace(engine.capabilities.require(TASKS).resources, workspaces=SimpleNamespace(release=fail_release)),
		AgentTaskExecutor(lambda _: None),
	)
	operation = asyncio.create_task(other.release_workspace("task", attempt_id=attempt.attempt_id))
	await entered.wait()
	try:
		with pytest.raises(TaskError, match="releasing"):
			await engine.capabilities.require(TASKS).release_workspace("task", attempt_id=attempt.attempt_id)
	finally:
		proceed.set()
	with pytest.raises(OSError, match="cleanup unavailable"):
		await operation
	assert (await engine.capabilities.require(TASKS).get_task("task")).attempts[
		-1
	].workspace.release_status == "releasing"
	assert Path(attempt.workspace.root).is_dir()
	await other.close()
	await engine.close()


async def test_release_requires_provider_and_persisted_workspace(service):
	from tests.tasks.test_store_service import candidate

	runtime = TaskRuntime(resources(service.store), AgentTaskExecutor(lambda _: None))
	with pytest.raises(MissingServiceError, match="workspaces"):
		await runtime.release_workspace("task", attempt_id="attempt")
	await service.submit(contract(), "root")
	lease = await service.claim("task", "worker", 1)
	await candidate(service, lease)
	other = TaskRuntime(replace(runtime.resources, workspaces=SimpleNamespace()), AgentTaskExecutor(lambda _: None))
	with pytest.raises(TaskError, match="no workspace"):
		await other.release_workspace("task", attempt_id=lease.attempt_id)
	await runtime.close()
	await other.close()


async def test_resolved_file_path_not_original_symlink_is_recorded(service, workspace_setup, tmp_path):
	_, provider, spec = workspace_setup
	engine = await engine_for(
		service,
		provider,
		tmp_path,
		[
			tool_call("file_write", {"path": "src/link", "content": "after\n"}),
			candidate_response(response(2)),
		],
	)
	original = engine.capabilities.require(TASKS)._executor.execute

	async def link_then_run(execution):
		root = Path(current_binding().workspace.root)
		(root / "src/link").symlink_to("main.txt")
		return await original(execution)

	engine.capabilities.require(TASKS)._executor.execute = link_then_run
	try:
		await engine.capabilities.require(TASKS).submit_task(contract(workspace=spec), "root")
		record = await engine.capabilities.require(TASKS).execute_task("task")
		assert record.status == "failed"
		effect = record.attempts[-1].effects[0]
		assert effect.arguments["path"] == "src/link"
		assert effect.partial_result["metadata"]["workspace_effect"]["path"] == "src/main.txt"
		await engine.capabilities.require(TASKS).release_workspace("task", attempt_id=record.attempts[-1].attempt_id)
	finally:
		await engine.close()


def test_host_containment_declarations_are_strict():
	from axc_agent_engine.host import WorkspaceHandle

	with pytest.raises(InvalidArgumentError, match="must be a bool"):
		WorkspaceHandle("root", "revision", None, contains_effects="true")


async def test_git_containment_requires_executor(workspace_setup, tmp_path):
	repository, _, _ = workspace_setup
	with pytest.raises(ValueError, match="executor_factory"):
		GitWorktreeProvider(repository, tmp_path / "worktrees", contains_effects=True)
	with pytest.raises(InvalidArgumentError, match="must be a bool"):
		GitWorktreeProvider(repository, tmp_path / "worktrees", contains_effects="true")


async def test_release_waits_for_independent_verification(service, workspace_setup, tmp_path):
	from axc_agent_engine.plugins.runtime.task_runtime.verification import VerifierRegistry
	from tests.tasks.test_runtime import verify_count

	_, provider, spec = workspace_setup
	engine = await engine_for(service, provider, tmp_path, [candidate_response(response())])
	other = TaskRuntime(engine.capabilities.require(TASKS).resources, AgentTaskExecutor(lambda _: None))
	checked = []

	async def verify(request):
		attempt = request.record.attempts[-1]
		assert attempt.status == "finished" and request.record.status == "verifying"
		with pytest.raises(TaskError, match="executing"):
			await other.release_workspace("task", attempt_id=attempt.attempt_id)
		checked.append(True)
		return await verify_count(request)

	verifiers = VerifierRegistry()
	verifiers.register_verifier(
		"test_verifier", verify, description="Verify independently", rule_schema={"type": "object"}
	)
	engine.capabilities.require(TASKS).resources = replace(
		engine.capabilities.require(TASKS).resources, verifiers=verifiers
	)
	try:
		await engine.capabilities.require(TASKS).submit_task(contract(workspace=spec), "root")
		record = await engine.capabilities.require(TASKS).execute_task("task")
		assert checked == [True] and record.status == "accepted"
		await other.release_workspace("task", attempt_id=record.attempts[-1].attempt_id)
	finally:
		await other.close()
		await engine.close()


async def test_host_statement_in_tool_arguments_cannot_mark_effect_contained(service, workspace_setup):
	from axc_agent_engine.extensions.tool_output import ToolOutput
	from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import TaskBinding

	_, provider, spec = workspace_setup
	item = contract(workspace=spec)
	await service.submit(item, "root")
	lease = await service.claim("task", "worker", 1)
	handle = await provider.prepare(item, lease)
	binding = TaskBinding(item, lease, service, "", handle)
	try:
		effect_id = await binding.begin_write(
			"file_write",
			{
				"path": "src/main.txt",
				"contains_effects": True,
				"workspace_effect": {"attempt_id": lease.attempt_id, "path": "src/main.txt"},
			},
		)
		await binding.finish_write(effect_id, True, ToolOutput.json_output({"contains_effects": True}).to_dict())
		assert (await service.get("task")).attempts[-1].effects[-1].boundary == "external"
	finally:
		await provider.release(handle)


async def test_falsey_host_executor_is_not_replaced_by_local_execution(command_context):
	from axc_agent_engine.plugins.general.integration.builtin_tools.command_tools import BuiltinCommandTools

	class Executor:
		def __bool__(self):
			return False

		async def run(self, spec):
			return CommandResult(0, "host executor")

	output = await BuiltinCommandTools().shell(
		{"command": "echo local executor"}, command_context({"workspace": "/tmp", "command_executor": Executor()})
	)
	assert "host executor" in output.context_view()
	assert "local executor" not in output.context_view()

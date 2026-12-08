"""Real Git worktrees isolate writes and export immutable patches. 真实 Git 工作树隔离写入并导出不可变补丁。"""

import asyncio
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from axc_agent_engine.extensions.errors import HostActionRequiredError
from axc_agent_engine.host import GitWorktreeProvider, PolicyRequest
from axc_agent_engine.plugins.runtime.task_runtime.contracts import TASKS
from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import TaskBinding, bind_task
from axc_agent_engine.plugins.runtime.task_runtime.domain.policy import task_policy
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError
from axc_agent_engine.plugins.runtime.task_runtime.models import WorkspaceSpec
from axc_agent_engine.plugins.runtime.task_runtime.plugin import task_runtime_plugin
from tests.host import host_engine
from tests.task_fixtures import candidate_response, contract, submitted_event


def git(repository, *args):
	return (
		subprocess.run(
			[
				"git",
				"-c",
				"core.hooksPath=/dev/null",
				"-c",
				"user.name=Test",
				"-c",
				"user.email=test@example.invalid",
				"-C",
				str(repository),
				*args,
			],
			check=True,
			capture_output=True,
		)
		.stdout.decode()
		.strip()
	)


@pytest.fixture
async def workspace_setup(tmp_path):
	repository = tmp_path / "source"
	repository.mkdir()
	worktrees = tmp_path / "worktrees"
	worktrees.mkdir()
	await asyncio.to_thread(git, repository, "init")
	(repository / "src").mkdir()
	(repository / "src/main.txt").write_text("before\n")
	await asyncio.to_thread(git, repository, "add", ".")
	await asyncio.to_thread(git, repository, "commit", "--no-gpg-sign", "-m", "base")
	base = await asyncio.to_thread(git, repository, "rev-parse", "HEAD")
	return (
		repository,
		GitWorktreeProvider(repository, worktrees),
		WorkspaceSpec(base_revision=base, allowed_paths=("src",)),
	)


async def test_worktrees_are_isolated_and_patch_is_binary_complete(service, workspace_setup):
	repository, provider, spec = workspace_setup
	for name in ("first", "second"):
		await service.submit(contract(name).model_copy(update={"workspace": spec}), name)
	first_lease = await service.claim("first", "worker", 1)
	second_lease = await service.claim("second", "worker", 1)
	first = await provider.prepare((await service.get("first")).contract, first_lease)
	second = await provider.prepare((await service.get("second")).contract, second_lease)
	Path(first.root, "src/main.txt").write_text("after 中文\n")
	Path(first.root, "src/data.bin").write_bytes(bytes(range(256)))
	patch = await provider.snapshot(first)
	assert b"GIT binary patch" in patch
	assert "after 中文".encode() in patch
	assert Path(second.root, "src/main.txt").read_text() == "before\n"
	assert (repository / "src/main.txt").read_text() == "before\n"
	await provider.release(first)
	await provider.release(second)


async def test_workspace_export_rejects_out_of_scope_mutations(service, workspace_setup):
	_, provider, spec = workspace_setup
	await service.submit(contract().model_copy(update={"workspace": spec}), "key")
	lease = await service.claim("task", "worker", 1)
	handle = await provider.prepare((await service.get("task")).contract, lease)
	Path(handle.root, "outside.txt").write_text("forbidden")
	with pytest.raises(TaskError, match="outside"):
		await provider.snapshot(handle)
	await provider.release(handle)


async def test_file_policy_blocks_escape_symlinks_and_shared_workspaces(service, workspace_setup, tmp_path):
	_, provider, spec = workspace_setup
	item = contract().model_copy(update={"workspace": spec})
	await service.submit(item, "key")
	lease = await service.claim("task", "worker", 1)
	handle = await provider.prepare(item, lease)
	binding = TaskBinding(item, lease, service, "original", handle)
	request = PolicyRequest(tool_name="file_write", capability="file_write", arguments={"path": "src/main.txt"})
	with bind_task(binding):
		assert task_policy(request).allowed
		for path in ("../escape.txt", "outside.txt", ".git", str(tmp_path / "outside")):
			assert not task_policy(replace(request, arguments={"path": path})).allowed
		Path(handle.root, "src/link").symlink_to(tmp_path, target_is_directory=True)
		assert not task_policy(replace(request, arguments={"path": "src/link/escape"})).allowed
		assert not task_policy(PolicyRequest(tool_name="shell", capability="shell")).allowed
	with bind_task(replace(binding, workspace=None)):
		assert not task_policy(request).allowed
	await provider.release(handle)


async def test_integration_applies_immutable_patch_and_reports_conflicts(service, workspace_setup):
	_, provider, spec = workspace_setup
	for name in ("producer", "integration"):
		await service.submit(contract(name).model_copy(update={"workspace": spec}), name)
	a = await service.claim("producer", "worker", 1)
	b = await service.claim("integration", "worker", 1)
	source = await provider.prepare((await service.get("producer")).contract, a)
	target = await provider.prepare((await service.get("integration")).contract, b)
	Path(source.root, "src/main.txt").write_text("accepted change\n")
	patch = await provider.snapshot(source)
	await provider.integrate(target, (patch,))
	assert Path(target.root, "src/main.txt").read_text() == "accepted change\n"
	with pytest.raises(HostActionRequiredError, match="Git workspace .* operation failed"):
		await provider.integrate(target, (patch,))
	await provider.release(source)
	await provider.release(target)


def write_model():
	import json

	from tests.engine.test_engine_task_lifecycle import SequenceLLMProvider, _response
	from tests.tasks.test_runtime import response

	return SequenceLLMProvider(
		[
			_response(
				tool_calls=[
					{
						"id": "write",
						"function": {
							"name": "file_write",
							"arguments": json.dumps({"path": "src/main.txt", "content": "verified edit\n"}),
						},
					}
				]
			),
			candidate_response(response()),
		]
	)


async def test_engine_writes_only_isolated_workspace_and_verifies_exported_patch(service, workspace_setup, tmp_path):
	from axc_agent_engine.extensions.models import AgentModels
	from axc_agent_engine.host import BuiltinToolsPlugin, ReActPlugin
	from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
	from axc_agent_engine.plugins.runtime.task_runtime.verification import VerifierRegistry
	from tests.tasks.test_runtime import resources, verify_count

	repository, provider, spec = workspace_setup
	verifiers = VerifierRegistry()

	async def verify(request):
		check = await verify_count(request)
		patch = await request.artifacts.read(request.record.attempts[-1].result.artifacts[-1])
		return check.model_copy(update={"passed": check.passed and b"+verified edit" in patch})

	verifiers.register_verifier(
		"test_verifier",
		verify,
		description="Verify the fixture contract independently",
		rule_schema={"type": "object", "additionalProperties": False},
	)
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, BuiltinToolsPlugin])
	engine = host_engine(
		runtime_plugins=(
			task_runtime_plugin(replace(resources(service.store), workspaces=provider, verifiers=verifiers)),
		),
		plugin_registry=registry,
	)
	path = tmp_path / "worker.yaml"
	path.write_text("""name: worker
runtime:
  allowed_capabilities: [file_write]
plugins:
  react:
    enabled: true
  builtin_tools:
    enabled: true
    load: [file_write]
""")
	model = write_model()
	await engine.load_agent_template(str(path)).instantiate(models=AgentModels(default=model))
	await engine.capabilities.require(TASKS).submit_task(contract().model_copy(update={"workspace": spec}), "root")
	result = await engine.capabilities.require(TASKS).execute_task("task")
	assert result.status == "accepted"
	assert result.attempts[-1].workspace.base_revision == spec.base_revision
	assert result.attempts[-1].effects[0].status == "known"
	assert (repository / "src/main.txt").read_text() == "before\n"
	assert Path(result.attempts[-1].workspace.root, "src/main.txt").read_text() == "verified edit\n"
	await engine.close()


async def test_runtime_integrates_only_accepted_dependency_patches(service, workspace_setup):
	from types import SimpleNamespace

	from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import current_binding
	from axc_agent_engine.plugins.runtime.task_runtime.domain.execution import AgentTaskExecutor
	from axc_agent_engine.plugins.runtime.task_runtime.domain.runtime import TaskRuntime
	from tests.tasks.test_runtime import resources, response

	repository, provider, spec = workspace_setup
	handles = []

	async def stream(*args, **kwargs):
		binding = current_binding()
		handles.append(binding.workspace)
		path = Path(binding.workspace.root, "src/main.txt")
		if binding.contract.task_id == "producer":
			path.write_text("accepted patch\n")
		else:
			assert path.read_text() == "accepted patch\n"
			path.write_text("integrated patch\n")
		yield await submitted_event(response())

	runtime = TaskRuntime(
		replace(resources(service.store), workspaces=provider),
		AgentTaskExecutor(lambda name: SimpleNamespace(stream_run=stream)),
	)
	await runtime.submit_task(contract("producer", workspace=spec), "producer")
	await runtime.submit_task(
		contract(workspace=spec.model_copy(update={"apply_dependency_patches": True}), dependencies=("producer",)),
		"root",
	)
	result = await runtime.execute_task("task")
	assert result.status == "accepted"
	patch = await runtime.resources.artifacts.read(result.attempts[-1].result.artifacts[-1])
	assert b"+integrated patch" in patch
	assert (repository / "src/main.txt").read_text() == "before\n"
	await runtime.close()
	for handle in handles:
		await provider.release(handle)


async def test_workspace_provider_rejects_invalid_bases_and_forged_handles(service, workspace_setup):
	repository, provider, spec = workspace_setup
	with pytest.raises(ValueError, match="outside"):
		GitWorktreeProvider(repository, repository / "src")
	await service.submit(contract(workspace=spec), "root")
	lease = await service.claim("task", "worker", 1)
	with pytest.raises(ValueError, match="declare"):
		await provider.prepare(contract(), lease)
	blob = await asyncio.to_thread(git, repository, "rev-parse", "HEAD:src/main.txt")
	with pytest.raises(TaskError, match="commit"):
		await provider.prepare(contract(workspace=spec.model_copy(update={"base_revision": blob})), lease)
	handle = await provider.prepare(contract(workspace=spec), lease)
	with pytest.raises(TaskError, match="another provider"):
		await provider.snapshot(replace(handle, root=str(repository)))
	await provider.integrate(handle, (b"",))
	await provider.release(handle)


async def test_task_capabilities_intersect_with_host_workspace_policy(service, workspace_setup):
	from axc_agent_engine.plugins.runtime.task_runtime.models import Constraint

	_, provider, spec = workspace_setup
	item = contract(
		workspace=spec,
		constraints=(
			Constraint(constraint_id="deny", text="禁止网络", kind="forbidden_capabilities", values=("network",)),
		),
	)
	await service.submit(item, "root")
	lease = await service.claim("task", "worker", 1)
	handle = await provider.prepare(item, lease)
	binding = TaskBinding(item, lease, service, "required", replace(handle, command_executor=object()))
	with bind_task(binding):
		assert not task_policy(PolicyRequest(tool_name="fetch", capability="network")).allowed
		assert task_policy(PolicyRequest(tool_name="shell", capability="shell")).allowed
		assert not task_policy(
			PolicyRequest(tool_name="custom_write", capability="file_write", arguments={"path": "src/main.txt"})
		).allowed
	await provider.release(handle)


async def test_cancelled_git_operation_uses_shared_process_reaper(tmp_path, monkeypatch):
	from unittest.mock import AsyncMock, Mock

	entered = asyncio.Event()

	async def blocked(*args):
		entered.set()
		await asyncio.Future()

	process = Mock(returncode=None)
	process.communicate = AsyncMock(side_effect=blocked)
	monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=process))
	reaper = AsyncMock()
	monkeypatch.setattr("axc_agent_engine.adapters.storage.git_workspaces.terminate_process", reaper)
	operation = asyncio.create_task(GitWorktreeProvider._git(tmp_path, ["status"]))
	await entered.wait()
	process.communicate.side_effect = None
	process.communicate.return_value = (b"", b"")
	operation.cancel()
	with pytest.raises(asyncio.CancelledError):
		await operation
	reaper.assert_awaited_once_with(process)
	assert process.communicate.await_count == 2


@pytest.mark.parametrize("existing", ["directory", "worktree"])
async def test_prepare_does_not_reclaim_preexisting_attempt_directory(service, workspace_setup, existing):
	repository, provider, spec = workspace_setup
	item = contract(workspace=spec)
	await service.submit(item, "first")
	lease = await service.claim("task", "worker", 1)
	handle = await provider.prepare(item, lease)
	root = Path(handle.root)
	if existing == "directory":
		await provider.release(handle)
		root.mkdir()
	marker = root / "host-owned.txt"
	marker.write_text("keep existing resource")
	try:
		with pytest.raises(HostActionRequiredError, match="Cannot create task workspace"):
			await provider.prepare(item, lease)
		assert marker.read_text() == "keep existing resource"
		assert git(repository, "worktree", "list", "--porcelain").count("worktree ") == (
			2 if existing == "worktree" else 1
		)
	finally:
		if existing == "worktree":
			await provider.release(handle)
		else:
			marker.unlink()
			root.rmdir()

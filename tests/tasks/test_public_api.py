"""Public task lifecycle, typed queries and error categories. 公开任务生命周期、类型化查询与异常分类。"""

import asyncio
import json

import pytest
from pydantic import ValidationError

from axc_agent_engine.host import (
	AttemptRecord,
	AttemptStatus,
	AxcError,
	EffectResolution,
	FileTaskArtifactStore,
	GitWorktreeProvider,
	HostActionRequiredError,
	InvalidArgumentError,
	InvalidTaskError,
	RequirementCheck,
	RequirementRevision,
	Requirements,
	RequirementVersion,
	StateConflictError,
	TaskArtifactStore,
	TaskConflictError,
	TaskEffect,
	TaskEvent,
	TaskNotFoundError,
	TaskRecord,
	TaskRuntime,
	canonical_json,
)
from tests.acceptance.test_task_delivery import (
	DeliveryModel,
	candidate,
	compose,
	contract,
	git,
	load_agent,
	repository_at,
	requirement,
	tool,
)


@pytest.fixture
async def public_tasks(tmp_path):
	workspace = repository_at(tmp_path)
	host, _ = await compose(tmp_path)
	await load_agent(
		host,
		tmp_path,
		"correction",
		DeliveryModel(
			[
				tool("file_write", {"path": "src/correction.txt", "content": "7\n"}),
				candidate(7),
			]
		),
	)
	try:
		tasks: TaskRuntime = host.tasks
		await requirement(tasks, "Write correction=7 and independently verify the saved file.")
		yield tasks, workspace
	finally:
		await host.close()


async def test_requirement_versions_remain_queryable_after_accepted_delivery(public_tasks):
	tasks, workspace = public_tasks
	submitted = await tasks.submit_task(contract("correction", workspace), "root")
	assert isinstance(submitted, TaskRecord)
	accepted = await tasks.execute_task("correction")
	assert accepted.status == "accepted"
	attempt: AttemptRecord = accepted.attempts[-1]
	assert attempt.status == AttemptStatus.FINISHED
	effect: TaskEffect = attempt.effects[0]
	assert effect.boundary == "workspace" and effect.status == "known"
	current = await tasks.check_requirements("correction")
	assert isinstance(current, RequirementCheck) and current.is_current
	requirements: Requirements = tasks.requirements
	assert not hasattr(requirements, "create_revision")
	assert not hasattr(requirements, "revise_revision")
	original = await requirements.get_latest("R1")
	revised = await tasks.requirements.revise(
		original.model_copy(update={"revision": 2, "source_text": "Next revision requires 8."}),
		expected_revision=1,
	)
	assert await tasks.requirements.get_revision("R1", revision=1) == original
	assert await tasks.requirements.get_latest("R1") == revised
	stale = await tasks.check_requirements("correction")
	version: RequirementVersion = stale.versions[0]
	assert not stale.is_current and version.revision == 1 and version.latest_revision == 2
	assert await tasks.get_task("correction") == accepted
	with pytest.raises(TaskConflictError, match="R1"):
		await tasks.requirements.revise(revised, expected_revision=1)


@pytest.mark.parametrize("method", ["get_task", "execute_task", "wait_task", "get_task_events", "check_requirements"])
async def test_missing_task_has_explicit_error_while_find_is_optional(public_tasks, method):
	tasks, _ = public_tasks
	assert await tasks.find_task("missing") is None
	with pytest.raises(TaskNotFoundError, match="missing") as error:
		await getattr(tasks, method)("missing")
	assert isinstance(error.value, AxcError)
	with pytest.raises(TaskNotFoundError, match="R404"):
		await tasks.requirements.get_latest("R404")
	with pytest.raises(TaskNotFoundError, match="R1/99"):
		await tasks.requirements.get_revision("R1", revision=99)


async def test_cancel_and_reconciliation_inputs_are_explicit_and_do_not_mutate_on_rejection(public_tasks):
	tasks, workspace = public_tasks
	record = await tasks.submit_task(contract("correction", workspace), "root")
	with pytest.raises(InvalidArgumentError, match="correction"):
		await tasks.cancel_task("correction", expected_version=record.state_version, reason="")
	with pytest.raises(InvalidTaskError, match="EffectResolution"):
		await tasks.reconcile_effects("correction", expected_version=record.state_version, resolution="safe_to_retry")
	with pytest.raises(StateConflictError):
		await tasks.reconcile_effects(
			"correction", expected_version=record.state_version, resolution=EffectResolution.SAFE_TO_RETRY
		)
	assert await tasks.get_task("correction") == record
	cancelled = await tasks.cancel_task("correction", expected_version=record.state_version, reason="No longer needed")
	assert isinstance(cancelled, TaskRecord) and cancelled.status == "cancelled" and not cancelled.attempts
	with pytest.raises(TaskConflictError):
		await tasks.cancel_task("correction", expected_version=record.state_version, reason="Stale version")
	events: list[TaskEvent] = await tasks.get_task_events("correction", after_sequence=record.state_version)
	assert events[-1].status == "cancelled"


@pytest.mark.parametrize("entry", ["constructor", "python", "json", "copy"])
def test_public_record_validation_uses_one_error_category_and_keeps_original_cause(entry):
	data = {"scope_id": "public", "requirement_id": "R7", "revision": 0, "source_text": "Requirement"}
	with pytest.raises(InvalidTaskError, match="RequirementRevision.*R7") as error:
		if entry == "constructor":
			RequirementRevision(**data)
		elif entry == "python":
			RequirementRevision.model_validate(data)
		elif entry == "json":
			RequirementRevision.model_validate_json(json.dumps(data))
		else:
			RequirementRevision(**{**data, "revision": 1}).model_copy(update={"revision": 0})
	assert isinstance(error.value, InvalidArgumentError)
	assert isinstance(error.value.__cause__, ValidationError)


@pytest.mark.parametrize("value", [float("nan"), {"unsupported"}, {"unsupported": object()}])
def test_canonical_json_rejects_non_json_and_matches_verifier_encoding(value):
	with pytest.raises(InvalidArgumentError, match="canonical JSON"):
		canonical_json(value)
	assert canonical_json({"z": 1, "a": "中文"}) == '{"a":"中文","z":1}'


def test_json_parse_errors_and_valid_strict_tuple_roundtrip_share_public_contract():
	with pytest.raises(InvalidTaskError, match="RequirementRevision"):
		RequirementRevision.model_validate_json("{")
	record = RequirementRevision(scope_id="public", requirement_id="R1", revision=1, source_text="Requirement")
	assert RequirementRevision.model_validate_json(record.model_dump_json()) == record


async def test_real_artifact_store_failures_keep_public_categories_and_delivered_content(public_tasks, tmp_path):
	tasks, workspace = public_tasks
	await tasks.submit_task(contract("correction", workspace), "root")
	accepted = await tasks.execute_task("correction")
	ref = accepted.attempts[-1].workspace.patch
	source: TaskArtifactStore = FileTaskArtifactStore(tmp_path / "artifacts")
	content = await source.read(ref)
	missing = tmp_path / "other-artifacts"
	missing.mkdir()
	store = FileTaskArtifactStore(missing)
	with pytest.raises(TaskNotFoundError, match=ref.artifact_id):
		await store.read(ref)
	missing.rmdir()
	with pytest.raises(HostActionRequiredError, match=ref.artifact_id) as error:
		await store.put(ref, content)
	assert isinstance(error.value.__cause__, OSError)
	assert await source.read(ref) == content
	with pytest.raises(InvalidArgumentError, match="other-artifacts"):
		FileTaskArtifactStore(missing)


@pytest.mark.parametrize("timeout_seconds", [None, 10.0])
async def test_wait_preserves_verifier_timeout_instead_of_reporting_its_own_deadline(tmp_path, timeout_seconds):
	failures = []

	async def verifier(request):
		try:
			async with asyncio.timeout(0.001):
				await asyncio.sleep(0.02)
		except TimeoutError as error:
			failures.append(error)
			raise

	workspace = repository_at(tmp_path)
	host, artifacts = await compose(tmp_path, verifier=verifier)
	try:
		await load_agent(
			host,
			tmp_path,
			"correction",
			DeliveryModel([tool("file_write", {"path": "src/correction.txt", "content": "7\n"}), candidate(7)]),
		)
		await requirement(host.tasks)
		await host.tasks.submit_task(contract("correction", workspace), "root")
		with pytest.raises(TimeoutError) as error:
			await host.tasks.wait_task("correction", timeout_seconds=timeout_seconds)
		assert error.value is failures[0]
		record = await host.tasks.get_task("correction")
		assert record.status == "blocked" and record.attempts[-1].reconciliation_required
		assert b"+7\n" in await artifacts.read(record.attempts[-1].workspace.patch)
	finally:
		await host.close()


@pytest.mark.parametrize("locked", [False, True])
async def test_executor_factory_failure_rolls_back_created_worktree_or_reports_cleanup_failure(tmp_path, locked):
	workspace = repository_at(tmp_path)
	worktrees = tmp_path / "worktrees"
	worktrees.mkdir()
	original = RuntimeError("Host command credentials unavailable")
	created = []

	def executor_factory(contract, root):
		created.append(root)
		if locked:
			git(tmp_path / "source", "worktree", "lock", root)
		raise original

	provider = GitWorktreeProvider(tmp_path / "source", worktrees, executor_factory)
	host, _ = await compose(tmp_path, workspace_provider=provider)
	try:
		await load_agent(host, tmp_path, "correction", DeliveryModel([candidate(7)]))
		await requirement(host.tasks)
		await host.tasks.submit_task(contract("correction", workspace), "root")
		with pytest.raises(HostActionRequiredError if locked else RuntimeError) as error:
			await host.tasks.execute_task("correction")
		assert (error.value.__context__ if locked else error.value) is original
		record = await host.tasks.get_task("correction")
		assert record.status == "blocked" and record.attempts[-1].workspace is None
		assert len(list(worktrees.iterdir())) == int(locked)
		assert git(tmp_path / "source", "worktree", "list", "--porcelain").count("worktree ") == 1 + int(locked)
	finally:
		await host.close()
		if locked:
			git(tmp_path / "source", "worktree", "unlock", created[0])
			git(tmp_path / "source", "worktree", "remove", "--force", created[0])
	assert not list(worktrees.iterdir())


@pytest.mark.parametrize("stop", ["task", "workers"])
async def test_cancellation_preserves_verifier_cleanup_failure_and_durable_evidence(tmp_path, stop):
	workspace = repository_at(tmp_path)
	started = asyncio.Event()
	original = RuntimeError("Verifier cleanup failed")

	async def verifier(request):
		started.set()
		try:
			await asyncio.Event().wait()
		finally:
			raise original

	host, artifacts = await compose(tmp_path, verifier=verifier)
	try:
		await load_agent(
			host,
			tmp_path,
			"correction",
			DeliveryModel([tool("file_write", {"path": "src/correction.txt", "content": "7\n"}), candidate(7)]),
		)
		await requirement(host.tasks)
		await host.tasks.submit_task(contract("correction", workspace), "root")
		operation = asyncio.create_task(
			host.tasks.execute_task("correction") if stop == "task" else host.tasks.run_workers()
		)
		await asyncio.wait_for(started.wait(), 5)
		if stop == "task":
			record = await host.tasks.get_task("correction")
			await host.tasks.cancel_task(
				"correction", expected_version=record.state_version, reason="Host cancellation"
			)
		else:
			operation.cancel()
		with pytest.raises(RuntimeError) as error:
			await operation
		assert error.value is original
		record = await host.tasks.get_task("correction")
		assert record.status == "blocked" and record.cancellation_requested == (stop == "task")
		assert record.attempts[-1].error == str(original) and record.attempts[-1].reconciliation_required
		assert b"+7\n" in await artifacts.read(record.attempts[-1].workspace.patch)
	finally:
		await host.close()
	reopened, _ = await compose(tmp_path)
	try:
		assert await reopened.tasks.get_task("correction") == record
	finally:
		await reopened.close()


def checkout_with_blocking_smudge(root):
	import shlex
	import sys

	workspace = repository_at(root)
	repository = root / "source"
	(repository / "src/delayed.txt").write_text("tracked checkout payload\n")
	(repository / ".gitattributes").write_text("src/delayed.txt filter=acceptance\n")
	git(repository, "add", ".")
	git(repository, "commit", "--no-gpg-sign", "-m", "filtered checkout")
	marker = root / "checkout-started"
	script = root / "smudge.py"
	script.write_text(
		"import os, pathlib, sys, time\n"
		f"pathlib.Path({str(marker)!r}).write_text('started')\n"
		"parent = os.getppid()\ndeadline = time.monotonic() + 10\n"
		"while os.getppid() == parent and time.monotonic() < deadline:\n\ttime.sleep(0.005)\n"
		"sys.stdout.write(sys.stdin.read())\n"
	)
	git(repository, "config", "filter.acceptance.smudge", f"{shlex.quote(sys.executable)} {shlex.quote(str(script))}")
	git(repository, "config", "filter.acceptance.required", "true")
	return workspace.model_copy(update={"base_revision": git(repository, "rev-parse", "HEAD")}), marker


async def test_task_cancellation_during_git_checkout_reclaims_unpublished_worktree(tmp_path):
	workspace, marker = checkout_with_blocking_smudge(tmp_path)
	host, _ = await compose(tmp_path)
	operation = None
	try:
		await load_agent(host, tmp_path, "correction", DeliveryModel([candidate(7)]))
		await requirement(host.tasks)
		await host.tasks.submit_task(contract("correction", workspace), "root")
		operation = asyncio.create_task(host.tasks.execute_task("correction"))
		async with asyncio.timeout(5):
			while not marker.exists():
				if operation.done():
					await operation
				await asyncio.sleep(0.005)
		record = await host.tasks.get_task("correction")
		await host.tasks.cancel_task("correction", expected_version=record.state_version, reason="Stop checkout")
		stopped = await asyncio.wait_for(operation, 5)
		assert stopped.cancellation_requested and stopped.status == "blocked"
		assert stopped.attempts[-1].workspace is None
		assert not list((tmp_path / "worktrees").iterdir())
		assert git(tmp_path / "source", "worktree", "list", "--porcelain").count("worktree ") == 1
		assert (tmp_path / "source/src/delayed.txt").read_text() == "tracked checkout payload\n"
	finally:
		await host.close()
		if operation is not None:
			await asyncio.gather(operation, return_exceptions=True)


async def test_git_checkout_filter_failure_reclaims_unpublished_worktree(tmp_path):
	workspace, _ = checkout_with_blocking_smudge(tmp_path)
	git(tmp_path / "source", "config", "filter.acceptance.smudge", "false")
	host, _ = await compose(tmp_path)
	try:
		await load_agent(host, tmp_path, "correction", DeliveryModel([candidate(7)]))
		await requirement(host.tasks)
		await host.tasks.submit_task(contract("correction", workspace), "root")
		with pytest.raises(HostActionRequiredError, match="filter"):
			await host.tasks.execute_task("correction")
		record = await host.tasks.get_task("correction")
		assert record.status == "blocked" and record.attempts[-1].workspace is None
		assert not list((tmp_path / "worktrees").iterdir())
		assert git(tmp_path / "source", "worktree", "list", "--porcelain").count("worktree ") == 1
	finally:
		await host.close()

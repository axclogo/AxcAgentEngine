"""Workspace handoff failures use real Git and SQLite resources. 工作区交付失败使用真实 Git 与 SQLite 资源。"""

from pathlib import Path

import pytest

from axc_agent_engine.host import EffectResolution, GitWorktreeProvider, HostActionRequiredError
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


class UnavailableWorkspaceStore(GitWorktreeProvider):
	def __init__(self, root, locked):
		super().__init__(root / "source", root / "worktrees")
		self.database = root / "tasks.sqlite"
		self.backup = root / "saved.sqlite"
		self.locked = locked
		self.created = None
		self.released = []

	async def prepare(self, contract, lease):
		handle = await super().prepare(contract, lease)
		self.created = handle
		if self.locked:
			git(self.database.parent / "source", "worktree", "lock", handle.root)
		self.database.rename(self.backup)
		self.database.mkdir()
		return handle

	async def release(self, handle):
		self.released.append(handle)
		try:
			await super().release(handle)
		finally:
			if self.database.is_dir():
				self.database.rmdir()
				self.backup.rename(self.database)


@pytest.mark.parametrize("locked", [False, True])
async def test_workspace_without_committed_record_is_released_after_real_database_failure(tmp_path, locked):
	workspace = repository_at(tmp_path)
	(tmp_path / "worktrees").mkdir()
	provider = UnavailableWorkspaceStore(tmp_path, locked)
	host, _ = await compose(tmp_path, workspace_provider=provider)
	try:
		await load_agent(host, tmp_path, "correction", DeliveryModel([candidate(7)]))
		await requirement(host.tasks)
		await host.tasks.submit_task(contract("correction", workspace), "correction")
		with pytest.raises(HostActionRequiredError) as caught:
			await host.tasks.execute_task("correction")
		assert provider.released == [provider.created]
		if locked:
			assert isinstance(caught.value.__context__, HostActionRequiredError)
			assert "Cannot access task database" in str(caught.value.__context__)
		else:
			assert "Cannot access task database" in str(caught.value)
		record = await host.tasks.get_task("correction")
		assert record.status == "blocked" and record.attempts[-1].workspace is None
		assert Path(provider.created.root).exists() is locked
		assert git(tmp_path / "source", "worktree", "list", "--porcelain").count("worktree ") == 1 + int(locked)
	finally:
		if provider.database.is_dir():
			provider.database.rmdir()
			provider.backup.rename(provider.database)
		if locked and provider.created is not None:
			git(tmp_path / "source", "worktree", "unlock", provider.created.root)
			await provider.release(provider.created)
		await host.close()


class LockedWorkspaceStore(GitWorktreeProvider):
	def __init__(self, root):
		import asyncio

		super().__init__(root / "source", root / "worktrees")
		self.database = root / "tasks.sqlite"
		self.prepared = asyncio.Event()
		self.lock = None

	async def prepare(self, contract, lease):
		import sqlite3

		handle = await super().prepare(contract, lease)
		self.lock = sqlite3.connect(self.database)
		self.lock.execute("BEGIN IMMEDIATE")
		self.prepared.set()
		return handle


async def test_shutdown_during_workspace_commit_waits_for_sqlite_before_deciding_ownership(tmp_path):
	import asyncio

	workspace = repository_at(tmp_path)
	(tmp_path / "worktrees").mkdir()
	provider = LockedWorkspaceStore(tmp_path)
	host, _ = await compose(tmp_path, workspace_provider=provider)
	await load_agent(host, tmp_path, "correction", DeliveryModel([]))
	await requirement(host.tasks)
	await host.tasks.submit_task(contract("correction", workspace), "correction")
	operation = asyncio.create_task(host.tasks.execute_task("correction"))
	await provider.prepared.wait()
	await asyncio.sleep(0.05)
	closing = asyncio.create_task(host.close())
	try:
		await asyncio.sleep(0.05)
		assert not closing.done()
	finally:
		provider.lock.rollback()
		provider.lock.close()
		await closing
	await operation
	reopened, _ = await compose(tmp_path)
	try:
		record = await reopened.tasks.get_task("correction")
		assert record.status == "blocked" and record.cancellation_requested
		assert record.attempts[-1].workspace is not None and not record.attempts[-1].effects
		assert Path(record.attempts[-1].workspace.root).is_dir()
		assert git(tmp_path / "source", "worktree", "list", "--porcelain").count("worktree ") == 2
		await reopened.tasks.reconcile_effects(
			"correction", expected_version=record.state_version, resolution=EffectResolution.STOP_WITH_KNOWN_EFFECTS
		)
		await reopened.tasks.release_workspace("correction", attempt_id=record.attempts[-1].attempt_id)
		assert not Path(record.attempts[-1].workspace.root).exists()
	finally:
		await reopened.close()


async def test_registered_workspace_is_retained_when_real_dependency_patches_conflict(tmp_path):
	workspace = repository_at(tmp_path)
	host, _ = await compose(tmp_path)
	try:
		await requirement(host.tasks)
		for name, value in (("a", 2), ("correction", 7)):
			await load_agent(
				host,
				tmp_path,
				name,
				DeliveryModel(
					[
						tool("file_write", {"path": f"src/{name}.txt", "content": f"{value}\n"}),
						tool("file_write", {"path": "src/shared.txt", "content": f"{value}\n"}),
						candidate(value),
					]
				),
			)
			await host.tasks.submit_task(contract(name, workspace), name)
			assert (await host.tasks.execute_task(name)).status == "accepted"
		await load_agent(host, tmp_path, "integration", DeliveryModel([]))
		await host.tasks.submit_task(
			contract(
				"integration",
				workspace.model_copy(update={"apply_dependency_patches": True}),
				dependencies=("a", "correction"),
			),
			"integration",
		)
		with pytest.raises(HostActionRequiredError, match="already exists"):
			await host.tasks.execute_task("integration")
		record = await host.tasks.get_task("integration")
		assert record.status == "blocked" and record.attempts[-1].workspace is not None
		root = Path(record.attempts[-1].workspace.root)
		assert (root / "src/shared.txt").read_text() == "2\n"
		assert not (tmp_path / "source/src/shared.txt").exists()
		await host.tasks.reconcile_effects(
			"integration", expected_version=record.state_version, resolution=EffectResolution.STOP_WITH_KNOWN_EFFECTS
		)
		await host.tasks.release_workspace("integration", attempt_id=record.attempts[-1].attempt_id)
		assert not root.exists()
	finally:
		await host.close()

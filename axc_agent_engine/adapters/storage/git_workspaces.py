"""Host-owned Git worktrees and immutable binary patches. 宿主持有的 Git 工作树和不可变二进制补丁。"""

import asyncio
import hashlib
import os
import shutil
from collections.abc import Callable
from pathlib import Path

from axc_agent_engine.adapters.commands.process import terminate_process
from axc_agent_engine.extensions.commands import CommandExecutor
from axc_agent_engine.extensions.errors import HostActionRequiredError, InvalidArgumentError
from axc_agent_engine.extensions.programs import ProgramExecutor
from axc_agent_engine.plugins.runtime.task_runtime.errors import InvalidTaskError, TaskErrorCode, TaskNotFoundError
from axc_agent_engine.plugins.runtime.task_runtime.models import TaskContract, TaskLease
from axc_agent_engine.plugins.runtime.task_runtime.ports import WorkspaceHandle


class GitWorktreeProvider:
	def __init__(
		self,
		repository: Path,
		worktree_root: Path,
		executor_factory: Callable[[TaskContract, str], CommandExecutor] | None = None,
		*,
		contains_effects: bool = False,
		program_executor_factory: Callable[[TaskContract, str], ProgramExecutor] | None = None,
	) -> None:
		try:
			self._repository = repository.resolve(strict=True)
			self._root = worktree_root.resolve(strict=True)
		except OSError as exc:
			raise InvalidArgumentError(
				f"Workspace paths {repository}, {worktree_root} are not accessible: {exc}"
			) from exc
		if self._root.is_relative_to(self._repository):
			raise InvalidArgumentError("Task worktrees must live outside the source repository")
		self._executor_factory = executor_factory
		self._program_executor_factory = program_executor_factory
		if type(contains_effects) is not bool:
			raise InvalidArgumentError("contains_effects must be a bool")
		if contains_effects and executor_factory is None and program_executor_factory is None:
			raise InvalidArgumentError("Effect containment requires an executor_factory or program_executor_factory")
		self._contains_effects = contains_effects

	async def prepare(self, contract: TaskContract, lease: TaskLease) -> WorkspaceHandle:
		if contract.workspace is None:
			raise InvalidArgumentError("Task does not declare a workspace")
		name = hashlib.sha256(f"{lease.scope_id}:{lease.task_id}:{lease.attempt_id}".encode()).hexdigest()
		root = self._root / name
		base = contract.workspace.base_revision
		kind = await self._git(self._repository, ["cat-file", "-t", base])
		if kind.strip() != b"commit":
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "Workspace base must identify a commit")
		try:
			root.mkdir()
		except OSError as exc:
			raise HostActionRequiredError(f"Cannot create task workspace {root}: {exc}") from exc
		handle = None
		try:
			await self._git(self._repository, ["worktree", "add", "--detach", "--", str(root), base])
			executor = self._executor_factory(contract, str(root)) if self._executor_factory is not None else None
			groups = (
				contract.workspace.allowed_paths,
				*(c.values for c in contract.constraints if c.kind == "allowed_paths"),
			)
			program = self._program_executor_factory(contract, str(root)) if self._program_executor_factory else None
			handle = WorkspaceHandle(str(root), base, lease, executor, groups, self._contains_effects, program)
			return handle
		finally:
			if handle is None:
				await self._rollback_prepare(root)

	async def _rollback_prepare(self, root: Path) -> None:
		"""Reclaim only our unpublished directory and Git registration. 仅回收本次创建且尚未交付的目录和 Git 登记。"""
		listing = await self._git(self._repository, ["worktree", "list", "--porcelain", "-z"])
		identity = b"worktree " + str(root).encode()
		for entry in listing.split(b"\0\0"):
			fields = entry.split(b"\0")
			if fields[0] != identity:
				continue
			if b"locked initializing" in fields:
				await self._git(self._repository, ["worktree", "unlock", "--", str(root)])
			await self._git(self._repository, ["worktree", "remove", "--force", "--", str(root)])
			return
		if root.exists():
			try:
				shutil.rmtree(root)
			except OSError as exc:
				raise HostActionRequiredError(f"Cannot remove unpublished task workspace {root}: {exc}") from exc

	async def snapshot(self, handle: WorkspaceHandle) -> bytes:
		root = self._validate_handle(handle)
		untracked = await self._git(root, ["ls-files", "--others", "--exclude-standard", "-z"])
		paths = [path.decode("utf-8") for path in untracked.split(b"\0") if path]
		if paths:
			await self._git(root, ["add", "--intent-to-add", "--", *paths])
		changed = await self._git(root, ["diff", "--name-only", "--no-renames", "-z", handle.base_revision, "--"])
		for relative in changed.split(b"\0"):
			if not relative:
				continue
			path = (root / relative.decode("utf-8")).resolve()
			if not path.is_relative_to(root) or any(
				not any(path.is_relative_to((root / value).resolve()) for value in group)
				for group in handle.allowed_paths
			):
				raise InvalidTaskError(TaskErrorCode.FORBIDDEN, "Workspace changed paths outside its allowed scope")
		return await self._git(root, ["diff", "--binary", "--no-ext-diff", "--no-textconv", handle.base_revision, "--"])

	async def integrate(self, handle: WorkspaceHandle, patches: tuple[bytes, ...]) -> None:
		root = self._validate_handle(handle)
		for patch in patches:
			if not patch:
				continue
			await self._git(root, ["apply", "--check", "--binary", "-"], patch)
			await self._git(root, ["apply", "--binary", "-"], patch)
		await self.snapshot(handle)

	async def release(self, handle: WorkspaceHandle) -> None:
		root = self._validate_handle(handle)
		await self._git(self._repository, ["worktree", "remove", "--force", "--", str(root)])

	def _validate_handle(self, handle: WorkspaceHandle) -> Path:
		try:
			root = Path(handle.root).resolve(strict=True)
		except FileNotFoundError as exc:
			raise TaskNotFoundError(TaskErrorCode.MISSING_REFERENCE, f"Workspace {handle.root} does not exist") from exc
		except OSError as exc:
			raise HostActionRequiredError(f"Cannot inspect workspace {handle.root}: {exc}") from exc
		name = hashlib.sha256(
			f"{handle.lease.scope_id}:{handle.lease.task_id}:{handle.lease.attempt_id}".encode()
		).hexdigest()
		if root != self._root / name:
			raise InvalidTaskError(TaskErrorCode.FORBIDDEN, "Workspace handle belongs to another provider or attempt")
		return root

	@staticmethod
	async def _git(root: Path, arguments: list[str], input_data: bytes | None = None) -> bytes:
		try:
			process = await asyncio.create_subprocess_exec(
				"git",
				"-c",
				"core.hooksPath=/dev/null",
				"-C",
				str(root),
				*arguments,
				stdout=asyncio.subprocess.PIPE,
				stderr=asyncio.subprocess.PIPE,
				stdin=asyncio.subprocess.PIPE,
				start_new_session=os.name == "posix",
			)
		except OSError as exc:
			raise HostActionRequiredError(f"Cannot start Git in workspace {root}: {exc}") from exc
		try:
			stdout, stderr = await process.communicate(input_data)
		except asyncio.CancelledError:
			await terminate_process(process)
			await process.communicate()
			raise
		if process.returncode != 0:
			raise HostActionRequiredError(
				f"Git workspace {root} operation failed: {stderr.decode('utf-8', errors='replace')}"
			)
		return stdout

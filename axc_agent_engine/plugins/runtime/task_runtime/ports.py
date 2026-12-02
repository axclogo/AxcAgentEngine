"""Host-owned transactional and artifact resources. 宿主持有的事务与产物资源接口。"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, TypeVar

from axc_agent_engine.extensions.commands import CommandExecutor
from axc_agent_engine.extensions.errors import InvalidArgumentError
from axc_agent_engine.extensions.programs import ProgramExecutor
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	ArtifactRef,
	RequirementRevision,
	TaskContract,
	TaskEvent,
	TaskLease,
	TaskRecord,
	ToolObservation,
)

T = TypeVar("T")


class TaskTransaction(Protocol):
	"""Bound to one scope and one atomic store transaction. 绑定单一作用域和原子存储事务。"""

	now: float

	def requirement(self, requirement_id: str, revision: int | None = None) -> RequirementRevision: ...
	def put_requirement(self, requirement: RequirementRevision) -> None: ...
	def task(self, task_id: str) -> TaskRecord: ...
	def tasks(self) -> list[TaskRecord]: ...
	def select_tasks(self, statuses: tuple[str, ...], after: str = "", limit: int = 100) -> list[TaskRecord]: ...
	def save_task(self, record: TaskRecord) -> None: ...
	def events(self, task_id: str, after: int = 0) -> list[TaskEvent]: ...
	def read_observations(self, task_id: str, attempt_id: str) -> tuple[ToolObservation, ...]: ...
	def save_read_observation(self, task_id: str, attempt_id: str, observation: ToolObservation) -> None: ...
	def submission(self, key: str) -> tuple[str, str] | None: ...
	def save_submission(self, key: str, task_id: str, digest: str) -> None: ...


class TaskStore(Protocol):
	"""Callbacks are synchronous domain operations, never model input. 回调是同步领域操作，不能来自模型。"""

	async def transact(self, scope_id: str, operation: Callable[[TaskTransaction], T]) -> T: ...
	async def read(self, scope_id: str, operation: Callable[[TaskTransaction], T]) -> T: ...


class TaskArtifactStore(Protocol):
	async def put(self, ref: ArtifactRef, content: bytes) -> None: ...
	async def read(self, ref: ArtifactRef) -> bytes: ...


@dataclass(frozen=True)
class WorkspaceHandle:
	root: str
	base_revision: str
	lease: TaskLease
	command_executor: CommandExecutor | None = None
	allowed_paths: tuple[tuple[str, ...], ...] = ()
	contains_effects: bool = False
	program_executor: ProgramExecutor | None = None

	def __post_init__(self) -> None:
		if type(self.contains_effects) is not bool:
			raise InvalidArgumentError("Workspace contains_effects must be a bool")


class WorkspaceProvider(Protocol):
	async def prepare(self, contract: TaskContract, lease: TaskLease) -> WorkspaceHandle: ...
	async def integrate(self, handle: WorkspaceHandle, patches: tuple[bytes, ...]) -> None: ...
	async def snapshot(self, handle: WorkspaceHandle) -> bytes: ...
	async def release(self, handle: WorkspaceHandle) -> None: ...

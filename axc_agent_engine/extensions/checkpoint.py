"""Execution checkpoint primitives.

This module is a storage-neutral foundation for durable execution. Core loops
can persist round, tool, POR, or simulation snapshots through CheckpointStore
without coupling to a database implementation.
持久执行的检查点接口。"""

from __future__ import annotations

import builtins
import time
import uuid
from copy import deepcopy
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable


class CheckpointStatus(StrEnum):
	"""Checkpoint lifecycle states. 检查点生命周期状态。"""

	RUNNING = "running"
	COMPLETED = "completed"
	FAILED = "failed"
	INTERRUPTED = "interrupted"


@dataclass(frozen=True)
class Checkpoint:
	"""A durable execution snapshot. 可持久化的执行快照。"""

	id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
	run_id: str = ""
	sequence: int = 0
	status: str = CheckpointStatus.RUNNING
	kind: str = "round"
	state: dict[str, Any] = field(default_factory=dict)
	metadata: dict[str, Any] = field(default_factory=dict)
	created_at: float = field(default_factory=time.time)

	def __post_init__(self) -> None:
		object.__setattr__(self, "state", deepcopy(self.state))
		object.__setattr__(self, "metadata", deepcopy(self.metadata))

	@property
	def forkable(self) -> bool:
		"""An exact cut with portable plugin state and settled writes. 插件状态可移植且写入已确定的切点。"""
		return self.fork_blocker is None

	@property
	def fork_blocker(self) -> str | None:
		if "task_attempt" in self.state:
			return "Task attempts cannot be forked outside TaskRuntime reconciliation"
		if pending := self.state.get("unsettled_writes"):
			return f"Fork requires reconciliation of unsettled writes: {list(pending)}"
		if reason := self.state.get("fork_blocker"):
			return reason
		if not isinstance(self.state.get("fork_state"), dict):
			return f"Checkpoint is not a forkable cut (phase={self.state.get('phase')})"
		return None

	def to_dict(self) -> dict[str, Any]:
		return {
			"id": self.id,
			"run_id": self.run_id,
			"sequence": self.sequence,
			"status": self.status,
			"kind": self.kind,
			"state": deepcopy(self.state),
			"metadata": deepcopy(self.metadata),
			"created_at": self.created_at,
		}


@dataclass(frozen=True)
class ForkedRun:
	"""New identities for an independently resumable branch. 可独立恢复的分支标识。"""

	run_id: str
	session_id: str


@dataclass(frozen=True)
class ForkFailure:
	"""Structured identifiers for a failed fork. 失败分叉的结构化定位信息。"""

	branch_run_id: str
	branch_session_id: str
	source_run_id: str
	source_checkpoint_id: str
	cause: str
	rollback_error: str = ""
	checkpoint_written: bool | None = None
	session_written: bool | None = None
	cleaned: bool = False


@dataclass(frozen=True)
class ForkCleanupResult:
	"""Outcome of cleaning a failed fork. 清理失败分叉的结果。"""

	branch_run_id: str
	branch_session_id: str
	cleaned: bool
	checkpoint_removed: bool
	session_removed: bool
	errors: tuple[str, ...] = ()


def attach_fork_failure(error: BaseException, failure: ForkFailure) -> None:
	"""Attach structured fork context to the original exception. 把结构化分叉信息附到原始异常上。"""
	error.fork_failure = failure  # type: ignore[attr-defined]


def fork_failure_of(error: BaseException) -> ForkFailure | None:
	"""Read structured fork context from an exception. 从异常读取结构化分叉信息。"""
	value = getattr(error, "fork_failure", None)
	return value if isinstance(value, ForkFailure) else None


@runtime_checkable
class CheckpointStore(Protocol):
	"""Stores durable execution checkpoints. 持久化执行检查点的存储接口。"""

	async def save(self, checkpoint: Checkpoint) -> None: ...
	async def latest(self, run_id: str) -> Checkpoint | None: ...
	async def list(self, run_id: str) -> list[Checkpoint]: ...
	async def list_runs(self, status: str | None = None, kind: str | None = None) -> builtins.list[str]: ...
	async def delete_run(self, run_id: str) -> None: ...


def fork_checkpoint(
	checkpoint: Checkpoint, branch: ForkedRun, scopes: dict, continuation: dict | None, version: int
) -> Checkpoint:
	"""Keep the continuation and rebind its execution identity. 保留续跑状态并重新绑定执行身份。"""
	state = checkpoint.state
	seed = {key: state[key] for key in ("phase", "kind", "cursor", "messages", "strategy", "fork_state")}
	seed.update(
		strategy_state=continuation,
		state_version=version,
		run_id=branch.run_id,
		owner=state.get("owner", {}),
		usage={"input_tokens": 0, "output_tokens": 0},
		payload={},
		plugin_scopes=scopes,
		metadata={
			"agent_name": state["metadata"]["agent_name"],
			"session_id": branch.session_id,
			"run_id": branch.run_id,
		},
	)
	if "result" in state:
		seed.update(result=state["result"], result_metadata={}, cursor={"current_round": 0})
	return Checkpoint(
		run_id=branch.run_id,
		sequence=1,
		kind=checkpoint.kind,
		status=checkpoint.status,
		state=seed,
		metadata={"forked_from": {"run_id": checkpoint.run_id, "checkpoint_id": checkpoint.id}},
	)

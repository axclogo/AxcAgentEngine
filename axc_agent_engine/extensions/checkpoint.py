"""Execution checkpoint primitives.

This module is a storage-neutral foundation for durable execution. Core loops
can persist round, tool, POR, or simulation snapshots through CheckpointStore
without coupling to a database implementation.
持久执行的检查点接口。"""

from __future__ import annotations

import time
import uuid
from copy import deepcopy
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol, TypedDict, runtime_checkable

from axc_agent_engine.extensions.errors import InvalidArgumentError


class CheckpointStatus(StrEnum):
	"""Checkpoint lifecycle states. 检查点生命周期状态。"""

	RUNNING = "running"
	COMPLETED = "completed"
	FAILED = "failed"
	INTERRUPTED = "interrupted"


class CheckpointData(TypedDict):
	id: str
	run_id: str
	sequence: int
	status: str
	kind: str
	state: dict[str, Any]
	metadata: dict[str, Any]
	created_at: float


@dataclass(frozen=True)
class CheckpointStoreStats:
	runs: int
	checkpoints: int
	max_runs: int | None
	max_checkpoints_per_run: int | None


@dataclass(frozen=True)
class Checkpoint:
	"""A durable execution snapshot. 可持久化的执行快照。"""

	run_id: str
	id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
	sequence: int = 0
	status: CheckpointStatus = CheckpointStatus.RUNNING
	kind: str = "round"
	state: dict[str, Any] = field(default_factory=dict)
	metadata: dict[str, Any] = field(default_factory=dict)
	created_at: float = field(default_factory=time.time)

	def __post_init__(self) -> None:
		for name, value in (("run_id", self.run_id), ("id", self.id), ("kind", self.kind)):
			if not isinstance(value, str) or not value.strip():
				raise InvalidArgumentError(f"Checkpoint {self.id}: {name} must be a nonempty string")
		if type(self.sequence) is not int or self.sequence < 0:
			raise InvalidArgumentError(f"Checkpoint {self.id}: sequence must be a non-negative integer")
		if not isinstance(self.status, CheckpointStatus):
			raise InvalidArgumentError(f"Checkpoint {self.id}: status must be CheckpointStatus")
		if not isinstance(self.state, dict) or not isinstance(self.metadata, dict):
			raise InvalidArgumentError(f"Checkpoint {self.id}: state and metadata must be dictionaries")
		object.__setattr__(self, "state", deepcopy(self.state))
		object.__setattr__(self, "metadata", deepcopy(self.metadata))

	@property
	def forkable(self) -> bool:
		"""An exact cut with portable plugin state and settled writes. 插件状态可移植且写入已确定的切点。"""
		return self.fork_blocker is None

	@property
	def fork_blocker(self) -> str | None:
		if pending := self.state.get("unsettled_writes"):
			return f"Fork requires reconciliation of unsettled writes: {list(pending)}"
		if reason := self.state.get("fork_blocker"):
			return reason
		if not isinstance(self.state.get("fork_state"), dict):
			return f"Checkpoint is not a forkable cut (phase={self.state.get('phase')})"
		return None

	def to_dict(self) -> CheckpointData:
		return {
			"id": self.id,
			"run_id": self.run_id,
			"sequence": self.sequence,
			"status": self.status.value,
			"kind": self.kind,
			"state": deepcopy(self.state),
			"metadata": deepcopy(self.metadata),
			"created_at": self.created_at,
		}

	@classmethod
	def from_dict(cls, data: CheckpointData) -> Checkpoint:
		"""Parse serialized checkpoint data; invalid fields raise InvalidArgumentError. 解析序列化检查点；非法字段抛参数异常。"""
		try:
			values: dict[str, Any] = dict(data)
			if values.keys() != CheckpointData.__required_keys__:
				raise InvalidArgumentError("Serialized checkpoint must contain exactly the CheckpointData fields")
			values["status"] = CheckpointStatus(data["status"])
			return cls(**values)
		except (KeyError, TypeError, ValueError) as exc:
			raise InvalidArgumentError(f"Invalid serialized checkpoint: {exc}") from exc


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

	async def save_checkpoint(self, checkpoint: Checkpoint) -> None:
		"""Persist a detached snapshot; invalid run identity raises InvalidArgumentError. 持久保存独立副本；非法运行标识抛参数异常。"""
		...

	async def find_latest_checkpoint(self, run_id: str) -> Checkpoint | None:
		"""Read the latest snapshot or None; no execution side effects. 读取最新快照或 None；不触发执行。"""
		...

	async def get_latest_checkpoint(self, run_id: str) -> Checkpoint:
		"""Read the latest snapshot; missing run raises NotFoundError. 读取最新快照；运行不存在抛 NotFoundError。"""
		...

	async def list_checkpoints(self, run_id: str) -> list[Checkpoint]:
		"""Read ordered snapshots; an absent run returns an empty list. 读取有序快照；不存在返回空列表。"""
		...

	async def list_runs(self, *, status: CheckpointStatus | None = None, kind: str | None = None) -> list[str]: ...
	async def delete_run(self, run_id: str) -> None: ...


def fork_checkpoint(
	checkpoint: Checkpoint, branch: ForkedRun, scopes: dict, continuation: dict | None, version: int
) -> Checkpoint:
	"""Keep the continuation and rebind its execution identity. 保留续跑状态并重新绑定执行身份。"""
	state = checkpoint.state
	seed = {
		key: state[key] for key in ("phase", "kind", "cursor", "messages", "system_prompt", "strategy", "fork_state")
	}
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

"""Host-supplied task resources and invocation identity. 宿主提供的任务资源与调用身份。"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from axc_agent_engine.plugins.task_runtime.ports import TaskArtifactStore, TaskStore, WorkspaceProvider
from axc_agent_engine.plugins.task_runtime.verification import VerifierRegistry


@dataclass(frozen=True)
class TaskRunIdentity:
	scope_id: str
	task_id: str
	root_task_id: str
	attempt_id: str
	run_id: str
	kind: Literal["execution", "reconciliation"]


TaskRunOptionsFactory = Callable[[TaskRunIdentity], dict]


@dataclass(frozen=True)
class TaskResources:
	scope_id: str
	store: TaskStore
	artifacts: TaskArtifactStore
	verifiers: VerifierRegistry
	max_concurrent: int = 4
	worker_id: str = ""
	workspaces: WorkspaceProvider | None = None
	run_options: TaskRunOptionsFactory | None = None

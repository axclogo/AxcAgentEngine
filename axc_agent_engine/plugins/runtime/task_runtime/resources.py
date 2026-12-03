"""Host-supplied task resources and invocation identity. 宿主提供的任务资源与调用身份。"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from pydantic import TypeAdapter, ValidationError

from axc_agent_engine.extensions.run_request import RunOptions
from axc_agent_engine.plugins.runtime.task_runtime.errors import InvalidTaskError, TaskErrorCode
from axc_agent_engine.plugins.runtime.task_runtime.models import Identifier
from axc_agent_engine.plugins.runtime.task_runtime.ports import TaskArtifactStore, TaskStore, WorkspaceProvider
from axc_agent_engine.plugins.runtime.task_runtime.verification import VerifierRegistry

if TYPE_CHECKING:
	from axc_agent_engine.extensions.agent_ports import Agent

TaskAgentResolver = Callable[[str], Awaitable["Agent"]]


@dataclass(frozen=True)
class TaskRunIdentity:
	scope_id: str
	task_id: str
	root_task_id: str
	attempt_id: str
	run_id: str
	kind: Literal["execution", "reconciliation"]


TaskRunOptionsFactory = Callable[[TaskRunIdentity], RunOptions]


@dataclass(frozen=True)
class TaskResources:
	scope_id: str
	store: TaskStore
	artifacts: TaskArtifactStore
	verifiers: VerifierRegistry
	max_concurrent: int = 4
	worker_id: str | None = None
	workspaces: WorkspaceProvider | None = None
	run_options: TaskRunOptionsFactory | None = None
	agent_resolver: TaskAgentResolver | None = None

	def __post_init__(self) -> None:
		if self.store is None or self.artifacts is None or self.verifiers is None:
			raise InvalidTaskError(
				TaskErrorCode.INVALID_CONTRACT, f"Task scope {self.scope_id} requires store, artifacts and verifiers"
			)
		if type(self.max_concurrent) is not int or self.max_concurrent < 1:
			raise InvalidTaskError(
				TaskErrorCode.INVALID_CONTRACT, f"Task scope {self.scope_id}: max_concurrent must be positive"
			)
		if self.run_options is not None and not callable(self.run_options):
			raise InvalidTaskError(
				TaskErrorCode.INVALID_CONTRACT, f"Task scope {self.scope_id}: run_options must be callable or None"
			)
		if self.agent_resolver is not None and not callable(self.agent_resolver):
			raise InvalidTaskError(TaskErrorCode.INVALID_CONTRACT, "agent_resolver must be callable or None")
		try:
			TypeAdapter(Identifier).validate_python(self.scope_id, strict=True)
			if self.worker_id is not None:
				TypeAdapter(Identifier).validate_python(self.worker_id, strict=True)
		except ValidationError as exc:
			raise InvalidTaskError(
				TaskErrorCode.INVALID_CONTRACT, f"Invalid task scope/worker identity: {exc}"
			) from exc

"""Trusted attempt authority travels outside model-controlled metadata. 可信尝试权限独立于模型可控 metadata 传递。"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from axc_agent_engine.tasks.contracts import TaskContract, TaskLease, TaskRecord
from axc_agent_engine.tasks.ownership import executing_task
from axc_agent_engine.tasks.ports import TaskArtifactStore, TaskTransaction, WorkspaceHandle
from axc_agent_engine.tasks.service import TaskService

if TYPE_CHECKING:
	from axc_agent_engine.core.context import ExecutionContext


@dataclass(frozen=True)
class TaskBinding:
	contract: TaskContract
	lease: TaskLease
	service: TaskService
	required_prompt: str
	workspace: WorkspaceHandle | None = None
	artifacts: TaskArtifactStore | None = None
	reconciliation_run_id: str = ""

	async def guard(self) -> None:
		self.service.check_scope(self.lease)
		await self.service.store.transact(self.lease.scope_id, self.authority)

	def authority(self, tx: TaskTransaction) -> TaskRecord:
		self.service.check_scope(self.lease)
		if self.reconciliation_run_id:
			from axc_agent_engine.tasks.reconciliation import root_authority

			return root_authority(tx, self)
		return executing_task(tx, self.lease)

	async def begin_write(self, tool_name: str, arguments: dict) -> str:
		from axc_agent_engine.tasks.effects import begin_effect
		from axc_agent_engine.tasks.errors import TaskError, TaskErrorCode

		if self.reconciliation_run_id:
			raise TaskError(TaskErrorCode.FORBIDDEN, "Reconciliation runs cannot execute writes")

		self.service.check_scope(self.lease)
		effect = await self.service.store.transact(
			self.lease.scope_id,
			lambda tx: begin_effect(tx, self.lease, tool_name, arguments),
		)
		return effect.effect_id

	async def finish_write(self, effect_id: str, known: bool, output: dict | None = None) -> None:
		from axc_agent_engine.tasks.effects import finish_effect

		self.service.check_scope(self.lease)
		await self.service.store.transact(
			self.lease.scope_id,
			lambda tx: finish_effect(tx, self.lease, effect_id, (known, output), self.workspace),
		)


_binding: ContextVar[TaskBinding | None] = ContextVar("task_attempt_binding", default=None)


def current_binding() -> TaskBinding | None:
	return _binding.get()


def apply_task_binding(ctx: "ExecutionContext") -> None:
	binding = current_binding()
	if binding is None:
		return
	ctx.runtime.required_task_context = binding.required_prompt
	if binding.workspace is not None:
		ctx.config = replace(ctx.config, workspace=binding.workspace.root)
		ctx.services = replace(ctx.services, command_executor=binding.workspace.command_executor)


@contextmanager
def bind_task(binding: TaskBinding | None) -> Iterator[None]:
	token = _binding.set(binding)
	try:
		yield
	finally:
		_binding.reset(token)

"""Task identity is independent from generic execution permits. 任务身份独立于通用执行配额。"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from axc_agent_engine.plugin_support.execution_slots import permit_scope


@dataclass(frozen=True)
class TaskExecutionScope:
	task_id: str


_scope: ContextVar[TaskExecutionScope | None] = ContextVar("task_execution_scope", default=None)


def execution_scope() -> TaskExecutionScope | None:
	return _scope.get()


@contextmanager
def task_execution_scope(task_id: str) -> Iterator[None]:
	token = _scope.set(TaskExecutionScope(task_id))
	try:
		with permit_scope():
			yield
	finally:
		_scope.reset(token)

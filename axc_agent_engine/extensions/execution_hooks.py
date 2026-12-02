"""Scoped execution extension contract. 有作用域的执行扩展契约。"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import TYPE_CHECKING

from axc_agent_engine.extensions.errors import AxcError, InvalidArgumentError, StateConflictError
from axc_agent_engine.extensions.policy import PolicyDecision
from axc_agent_engine.extensions.programs import ProgramExecutor

if TYPE_CHECKING:
	from axc_agent_engine.extensions.checkpoint import Checkpoint
	from axc_agent_engine.extensions.execution import ExecutionContext
	from axc_agent_engine.extensions.policy import PolicyRequest
	from axc_agent_engine.extensions.runtime_ports import ToolRegistryPort
	from axc_agent_engine.extensions.strategy import ExecutionLoop, StrategyRuntime
	from axc_agent_engine.extensions.tool_call import ToolCallRuntime
	from axc_agent_engine.extensions.tool_result import ToolResult


class CorrectableToolError(InvalidArgumentError):
	"""A rejected proposal may be corrected before side effects. 副作用前拒绝的提案可以纠正。"""


class ExecutionAuthorityError(AxcError, ValueError):
	"""Invalid execution authority must abort instead of retrying. 无效执行权限必须中止而非重试。"""


class InvocationHooks:
	"""Extension-owned observation of one tool invocation. 扩展持有单次工具调用的观测。"""

	async def guard(self) -> None:
		pass

	async def before(self) -> None:
		pass

	async def after(self, result: "ToolResult") -> None:
		pass


class ExecutionHooks:
	"""Default execution contract without optional domain rules. 不包含可选领域规则的默认执行契约。"""

	def program_executor(self, default: ProgramExecutor) -> ProgramExecutor:
		return default

	def prepare_context(self, ctx: "ExecutionContext") -> None:
		pass

	def select_loop(self, strategy: str, runtime: "StrategyRuntime", settings: dict) -> "ExecutionLoop | None":
		return None

	def receipt_message(self, ctx: "ExecutionContext") -> dict | None:
		return None

	def required_prompt(self, ctx: "ExecutionContext") -> str:
		return ""

	def file_receipt(self, path: Path) -> dict:
		return {}

	async def approval_preview(self, ctx: "ExecutionContext", arguments: dict) -> dict:
		return {}

	def registry(self, registry: "ToolRegistryPort") -> "ToolRegistryPort":
		return registry

	def checkpoint(self, fields: dict) -> None:
		pass

	def validate_resume(self, checkpoint: "Checkpoint") -> None:
		if checkpoint.state.get("resume_authority"):
			raise StateConflictError(f"Run {checkpoint.run_id!r} requires its owning execution extension to resume")

	async def guard(self) -> None:
		pass

	async def model_messages(self, ctx: "ExecutionContext", messages: list[dict]) -> None:
		pass

	def policy(self, request: "PolicyRequest") -> PolicyDecision:
		return PolicyDecision(True)

	def tool_invocation(self, runtime: "ToolCallRuntime", ctx: "ExecutionContext") -> InvocationHooks:
		return InvocationHooks()

	async def result_submitted(self, error: str) -> bool:
		return False

	def budget_error(self, message: str) -> ValueError:
		return ValueError(message)

	def context_error(self, message: str) -> ValueError:
		return ValueError(message)


_default_hooks = ExecutionHooks()
_hooks: ContextVar[ExecutionHooks | None] = ContextVar("execution_hooks", default=None)


def current_execution_hooks() -> ExecutionHooks:
	hooks = _hooks.get()
	return hooks if hooks is not None else _default_hooks


@contextmanager
def bind_execution_hooks(hooks: ExecutionHooks) -> Iterator[None]:
	if _hooks.get() is not None:
		raise RuntimeError("An execution authority is already bound; replacement must be explicit")
	token = _hooks.set(hooks)
	try:
		yield
	finally:
		_hooks.reset(token)


@contextmanager
def replace_execution_hooks(expected: ExecutionHooks, replacement: ExecutionHooks) -> Iterator[None]:
	"""Replace only the authority observed by the owner. 仅替换持有者明确观测到的权限。"""
	if current_execution_hooks() is not expected:
		raise RuntimeError("Execution authority changed before replacement")
	token = _hooks.set(replacement)
	try:
		yield
	finally:
		_hooks.reset(token)

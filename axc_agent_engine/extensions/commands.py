"""Sandbox command data contracts and protocols. 沙箱命令的数据结构与接口。"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from axc_agent_engine.extensions.errors import InvalidArgumentError
from axc_agent_engine.extensions.risk import RiskAssessment


@dataclass(frozen=True)
class CommandSpec:
	"""Description of a command execution request. 命令执行请求的数据结构。"""

	argv: list[str] = field(default_factory=list)
	command: str | None = None
	cwd: str | None = None
	timeout: float | None = 60
	env: dict[str, str] = field(default_factory=dict)
	use_shell: bool = False

	def __post_init__(self) -> None:
		if self.use_shell:
			if not isinstance(self.command, str) or not self.command.strip():
				raise InvalidArgumentError("command is required for shell execution")
			if self.argv:
				raise InvalidArgumentError("Shell execution accepts command, not argv")
		elif not self.argv or any(not isinstance(arg, str) for arg in self.argv) or not self.argv[0]:
			raise InvalidArgumentError("argv is required for direct execution")
		elif self.command is not None:
			raise InvalidArgumentError("Direct execution accepts argv, not command")
		if self.cwd is not None and (not isinstance(self.cwd, str) or not self.cwd.strip()):
			raise InvalidArgumentError(f"Command cwd must be a nonempty path or None: {self.cwd!r}")
		if self.timeout is not None and (
			type(self.timeout) not in (int, float) or not math.isfinite(self.timeout) or self.timeout <= 0
		):
			raise InvalidArgumentError(f"Command timeout must be positive finite seconds or None: {self.timeout!r}")


@dataclass(frozen=True)
class CommandResult:
	"""Result returned by a CommandExecutor. 命令执行器返回的结果。"""

	exit_code: int
	stdout: str = ""
	stderr: str = ""
	duration_ms: int = 0
	timed_out: bool = False
	stdout_path: str | None = None
	stderr_path: str | None = None


@runtime_checkable
class CommandExecutor(Protocol):
	"""Executes commands behind a sandbox boundary. 在沙箱边界内执行命令。"""

	async def run(self, spec: CommandSpec) -> CommandResult: ...


@runtime_checkable
class CommandPolicy(Protocol):
	"""Assesses whether a command may execute. 判断命令是否获准执行。"""

	def assess(self, spec: CommandSpec) -> RiskAssessment: ...


@runtime_checkable
class SandboxProvider(Protocol):
	"""Factory for workspace-scoped sandbox executors. 创建限定于工作区的沙箱执行器。"""

	def command_executor(self) -> CommandExecutor: ...
	def python(self) -> object: ...
	def powershell(self) -> object: ...

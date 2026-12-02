"""Owned application processes and bounded command contracts. 应用进程归属与有界命令契约。"""

from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from axc_agent_engine.extensions.commands import CommandResult
from axc_agent_engine.kernel import ServiceKey


class LaunchSpec(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	argv: tuple[str, ...] = Field(min_length=1)
	cwd: str
	env: dict[str, str] = {}
	ready_text: str = ""
	ready_port: int | None = Field(default=None, ge=1, le=65535)
	startup_timeout: float = Field(default=15, gt=0, le=300)
	lifetime: float = Field(default=300, gt=0, le=3600)
	max_log_bytes: int = Field(default=8_000_000, gt=0)
	label: str = "application"


class CommandRequest(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	argv: tuple[str, ...] = Field(min_length=1)
	cwd: str
	env: dict[str, str] = {}
	timeout: float = Field(default=60, gt=0, le=600)
	outputs: tuple[str, ...] = ()


class ProcessRecord(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	id: str
	spec: LaunchSpec
	status: Literal["starting", "running", "exited", "failed", "stopped", "expired", "unknown"]
	log_path: str
	resource_id: str = ""
	exit_code: int | None = None
	detail: str = ""


@runtime_checkable
class ProcessHandle(Protocol):
	@property
	def identity(self) -> str: ...

	@property
	def returncode(self) -> int | None: ...
	async def wait(self) -> int: ...
	async def terminate(self) -> None: ...


@runtime_checkable
class ProcessDriver(Protocol):
	async def launch(self, spec: LaunchSpec, log: Path) -> ProcessHandle: ...


@runtime_checkable
class RuntimePort(Protocol):
	def list_processes(self, after: str = "", limit: int = 100) -> tuple[ProcessRecord, ...]: ...
	async def start(self, spec: LaunchSpec) -> ProcessRecord: ...
	def read(self, process_id: str) -> ProcessRecord: ...
	def logs(self, process_id: str, offset: int = 0, limit: int = 65536) -> dict: ...
	async def stop(self, process_id: str) -> ProcessRecord: ...
	async def restart(self, process_id: str) -> ProcessRecord: ...
	def resolve_stopped(self, process_id: str, evidence: str) -> ProcessRecord: ...
	async def command(self, request: CommandRequest) -> CommandResult: ...


RUNTIME = ServiceKey[RuntimePort]("app.runtime.v1", RuntimePort)

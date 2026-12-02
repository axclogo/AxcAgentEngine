"""Host-owned program execution and loop contracts. 宿主持有的程序执行与循环契约。"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from axc_agent_engine.extensions.strategy import ExecutionLoop, StrategyRuntime
from axc_agent_engine.kernel import ServiceKey

ProgramDispatch = Callable[[list[dict]], Awaitable[list[dict]]]


@dataclass(frozen=True)
class ProgramRequest:
	code: str
	workspace: str
	timeout: float = 60
	max_output_bytes: int = 65536


@dataclass(frozen=True)
class ProgramResult:
	stdout: str
	stderr: str
	exit_code: int


@runtime_checkable
class ProgramExecutor(Protocol):
	"""Execute Python via the host and join dispatch before returning. 通过宿主执行 Python，返回前等待工具调用结束。"""

	async def run(self, request: ProgramRequest, dispatch: ProgramDispatch) -> ProgramResult: ...


class ProgramLoopFactory(Protocol):
	def __call__(
		self, runtime: StrategyRuntime, executor: ProgramExecutor, mode: str, settings: dict
	) -> ExecutionLoop: ...


PROGRAM_LOOP_FACTORY = ServiceKey[ProgramLoopFactory]("runtime.program_loop_factory")

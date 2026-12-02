"""Reclaim an owned foreground process and its children. 回收自有前台进程及其子进程。"""

import asyncio
import os
import signal
from contextlib import suppress
from pathlib import Path


async def terminate_process(proc: asyncio.subprocess.Process) -> None:
	if os.name == "posix":
		with suppress(ProcessLookupError):
			os.killpg(proc.pid, signal.SIGKILL)
	elif proc.returncode is None:
		killer = await asyncio.create_subprocess_exec(
			str(Path(os.environ["SystemRoot"]) / "System32" / "taskkill.exe"),
			"/F",
			"/T",
			"/PID",
			str(proc.pid),
			stdout=asyncio.subprocess.DEVNULL,
			stderr=asyncio.subprocess.DEVNULL,
		)
		await killer.wait()
		if proc.returncode is None:
			with suppress(ProcessLookupError):
				proc.kill()
	await proc.wait()

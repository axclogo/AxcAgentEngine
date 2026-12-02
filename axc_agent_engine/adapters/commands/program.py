"""Explicit local Python program adapter. 显式选择的本地 Python 程序适配器。"""

import asyncio
import codecs
import json
import os
import sys
from pathlib import Path

from axc_agent_engine.adapters.commands.process import terminate_process
from axc_agent_engine.extensions.programs import ProgramDispatch, ProgramRequest, ProgramResult
from axc_agent_engine.plugin_support.streams import cancel_all_and_wait


class LocalPythonProgramExecutor:
	"""Host-selected local execution, without filesystem/network isolation. 宿主选择的本地执行，不隔离文件和网络。"""

	def __init__(self, python: str | None = None) -> None:
		self.python = sys.executable if python is None else python

	async def run(self, request: ProgramRequest, dispatch: ProgramDispatch) -> ProgramResult:
		if request.timeout <= 0 or request.max_output_bytes < 1:
			raise ValueError("Program timeout and output limit must be positive")
		launch = asyncio.create_task(
			asyncio.create_subprocess_exec(
				self.python,
				"-I",
				"-u",
				str(Path(__file__).with_name("program_worker.py")),
				stdin=asyncio.subprocess.PIPE,
				stdout=asyncio.subprocess.PIPE,
				stderr=asyncio.subprocess.PIPE,
				cwd=request.workspace or None,
				start_new_session=os.name == "posix",
				limit=max(65536, request.max_output_bytes * 6),
			)
		)
		try:
			process = await asyncio.shield(launch)
			async with asyncio.timeout(request.timeout):
				return await _exchange(process, request, dispatch)
		finally:
			await terminate_process(await launch)


async def _exchange(process, request: ProgramRequest, dispatch: ProgramDispatch) -> ProgramResult:
	assert process.stdin is not None and process.stdout is not None and process.stderr is not None
	process.stdin.write((json.dumps({"code": request.code}) + "\n").encode())
	await process.stdin.drain()
	output: list[str] = []
	errors: list[str] = []
	budget = [request.max_output_bytes]
	tasks = [
		asyncio.create_task(_requests(process, dispatch, output, budget)),
		asyncio.create_task(_errors(process.stderr, errors, budget)),
	]
	try:
		await asyncio.gather(*tasks)
		code = await process.wait()
		return ProgramResult("".join(output), "".join(errors), code)
	finally:
		await cancel_all_and_wait(tasks)


def _consume(text: str, output: list[str], budget: list[int]) -> None:
	budget[0] -= len(text.encode("utf-8"))
	if budget[0] < 0:
		raise ValueError("Program output exceeds max_output_bytes")
	output.append(text)


async def _errors(stream, output: list[str], budget: list[int]) -> None:
	decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
	while chunk := await stream.read(4096):
		_consume(decoder.decode(chunk), output, budget)
	_consume(decoder.decode(b"", final=True), output, budget)


async def _requests(process, dispatch: ProgramDispatch, output: list[str], budget: list[int]) -> None:
	while line := await process.stdout.readline():
		frame = json.loads(line)
		if set(frame) == {"output"} and isinstance(frame["output"], str):
			_consume(frame["output"], output, budget)
		elif set(frame) == {"calls"} and isinstance(frame["calls"], list):
			results = await dispatch(frame["calls"])
			process.stdin.write((json.dumps({"results": results}) + "\n").encode())
			await process.stdin.drain()
		else:
			raise ValueError("Invalid program bridge frame")

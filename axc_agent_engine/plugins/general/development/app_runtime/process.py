"""Host-selected local POSIX process ownership. 宿主显式选择的本地 POSIX 进程归属。"""

import asyncio
import os
import signal

from .contracts import LaunchSpec


class LocalProcessHandle:
	def __init__(self, process):
		self._process = process
		self._closed = False
		self._termination: asyncio.Task | None = None

	@property
	def identity(self):
		return str(self._process.pid)

	@property
	def returncode(self):
		return self._process.returncode

	async def wait(self):
		return await self._process.wait()

	async def terminate(self):
		if self._closed:
			return
		if self._termination is None or self._termination.done():
			self._termination = asyncio.create_task(self._terminate())
		cancelled = False
		while not self._termination.done():
			try:
				await asyncio.shield(self._termination)
			except asyncio.CancelledError:
				cancelled = True
		self._termination.result()
		if cancelled:
			raise asyncio.CancelledError

	async def _terminate(self):
		try:
			os.killpg(self._process.pid, signal.SIGTERM)
		except ProcessLookupError:
			pass
		try:
			await asyncio.wait_for(self._process.wait(), 2)
		except TimeoutError:
			pass
		try:
			os.killpg(self._process.pid, signal.SIGKILL)
		except ProcessLookupError:
			pass
		await self._process.wait()
		self._closed = True


class LocalProcessDriver:
	"""Each launch transfers only that process tree to its caller. 每次启动只转移对应进程树的归属。"""

	async def launch(self, spec: LaunchSpec, log):
		if os.name != "posix":
			raise OSError("LocalProcessDriver requires POSIX; inject a platform process-tree driver on Windows")
		env = {**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", **spec.env}
		with log.open("xb") as stream:
			launch = asyncio.create_task(
				asyncio.create_subprocess_exec(
					*spec.argv,
					cwd=spec.cwd,
					env=env,
					stdout=stream,
					stderr=stream,
					start_new_session=True,
				)
			)
			try:
				return LocalProcessHandle(await asyncio.shield(launch))
			except asyncio.CancelledError:
				await LocalProcessHandle(await launch).terminate()
				raise

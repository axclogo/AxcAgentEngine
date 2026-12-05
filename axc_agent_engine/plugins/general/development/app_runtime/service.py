"""Bounded application sessions with durable observations. 有界应用会话与持久观测记录。"""

import asyncio
import time
from pathlib import Path
from uuid import uuid4

from axc_agent_engine.extensions.commands import CommandSpec
from axc_agent_engine.extensions.errors import StateConflictError

from .contracts import CommandRequest, LaunchSpec, ProcessHandle, ProcessRecord


async def join_cancelled(tasks):
	results = await asyncio.gather(*tasks, return_exceptions=True)
	errors = [
		item for item in results if isinstance(item, BaseException) and not isinstance(item, asyncio.CancelledError)
	]
	if errors:
		raise BaseExceptionGroup("Application cleanup failed", errors)


class AppRuntime:
	def __init__(self, root: Path, driver, commands, *, max_processes: int = 1):
		self.root = root.resolve()
		self.root.mkdir(parents=True, exist_ok=True)
		if max_processes < 1:
			raise ValueError("max_processes must be positive")
		self._driver, self._commands, self._limit = driver, commands, max_processes
		self._handles: dict[str, ProcessHandle] = {}
		self._monitors: dict[str, asyncio.Task] = {}
		self._calls: dict[asyncio.Task, str | None] = {}
		self._closed = False
		for path in self.root.glob("*.json"):
			record = ProcessRecord.model_validate_json(path.read_text())
			if record.status in {"starting", "running"}:
				self._write(
					record.model_copy(update={"status": "unknown", "detail": "Host stopped; reconcile externally"})
				)

	def _write(self, record):
		path = self.root / f"{record.id}.json"
		staging = path.with_suffix(".tmp")
		staging.write_text(record.model_dump_json())
		staging.replace(path)
		return record

	def read(self, process_id):
		if not process_id.isalnum():
			raise ValueError("Invalid process ID")
		return ProcessRecord.model_validate_json((self.root / f"{process_id}.json").read_text())

	def _update(self, process_id, **changes):
		return self._write(self.read(process_id).model_copy(update=changes))

	def list_processes(self, after="", limit=100):
		if type(limit) is not int or not 1 <= limit <= 1000:
			raise ValueError("Process page limit must be between 1 and 1000")
		paths = sorted(path for path in self.root.glob("*.json") if path.stem > after)
		return tuple(self.read(path.stem) for path in paths[:limit])

	def logs(self, process_id, offset=0, limit=65536):
		if offset < 0 or not 1 <= limit <= 1_000_000:
			raise ValueError("Invalid log range")
		with Path(self.read(process_id).log_path).open("rb") as stream:
			stream.seek(offset)
			data = stream.read(limit)
		return {"text": data.decode("utf-8", errors="replace"), "next_offset": offset + len(data)}

	async def start(self, spec: LaunchSpec):
		if self._closed:
			raise RuntimeError("Application runtime closed")
		if (
			len(self._handles) + sum(identifier not in self._handles for identifier in self._calls.values())
			>= self._limit
		):
			raise StateConflictError("Application concurrency limit reached")
		spec = LaunchSpec.model_validate(spec.model_dump())
		if not Path(spec.cwd).is_dir():
			raise FileNotFoundError(spec.cwd)
		current = asyncio.current_task()
		assert current is not None
		identifier = uuid4().hex
		log = self.root / f"{identifier}.log"
		self._write(ProcessRecord(id=identifier, spec=spec, status="starting", log_path=str(log)))
		self._calls[current] = identifier
		ready = False
		try:
			self._handles[identifier] = await self._driver.launch(spec, log)
			self._update(identifier, resource_id=self._handles[identifier].identity)
			await self._ready(identifier)
			self._update(identifier, status="running")
			self._monitors[identifier] = asyncio.create_task(self._monitor(identifier))
			ready = True
			return self.read(identifier)
		finally:
			try:
				if not ready:
					self._update(identifier, status="failed", detail="Startup interrupted or failed; inspect logs")
					await self._terminate(identifier)
			finally:
				self._calls.pop(current, None)

	async def _terminate(self, identifier):
		handle = self._handles.get(identifier)
		if handle is not None:
			await handle.terminate()
			self._handles.pop(identifier)

	async def _ready(self, identifier):
		record = self.read(identifier)
		handle, spec = self._handles[identifier], record.spec
		async with asyncio.timeout(spec.startup_timeout):
			while True:
				if handle.returncode is not None:
					raise RuntimeError(f"Application exited before readiness: {identifier}; {record.log_path}")
				text_ready = not spec.ready_text or spec.ready_text in Path(record.log_path).read_text(errors="replace")
				if text_ready and (spec.ready_port is None or await self._port_ready(spec.ready_port)):
					return
				if Path(record.log_path).stat().st_size > spec.max_log_bytes:
					raise RuntimeError(f"Application startup log quota exceeded: {identifier}")
				await asyncio.sleep(0.05)

	async def _port_ready(self, port):
		try:
			_, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), 0.2)
		except (ConnectionRefusedError, TimeoutError):
			return False
		writer.close()
		await writer.wait_closed()
		return True

	async def _monitor(self, identifier):
		record = self.read(identifier)
		handle, start = self._handles[identifier], time.monotonic()
		try:
			while handle.returncode is None:
				if Path(record.log_path).stat().st_size > record.spec.max_log_bytes:
					self._update(identifier, status="failed", detail="Log quota exceeded")
					return
				if time.monotonic() - start >= record.spec.lifetime:
					self._update(identifier, status="expired", detail="Configured process lifetime exceeded")
					return
				await asyncio.sleep(0.1)
			self._update(
				identifier, status="exited" if handle.returncode == 0 else "failed", exit_code=handle.returncode
			)
		finally:
			await handle.terminate()
			self._handles.pop(identifier, None)

	async def stop(self, process_id):
		record = self.read(process_id)
		if record.status == "unknown":
			raise StateConflictError("Cannot stop an unowned process after restart; host must reconcile")
		starts = tuple(call for call, identifier in self._calls.items() if identifier == process_id)
		for call in starts:
			call.cancel()
		await join_cancelled(starts)
		monitor = self._monitors.get(process_id)
		if monitor is None:
			await self._terminate(process_id)
		else:
			if monitor.done() and process_id in self._handles:
				await self._handles[process_id].terminate()
				self._handles.pop(process_id)
				if not monitor.cancelled():
					monitor.exception()
				self._monitors.pop(process_id)
				return self._update(process_id, status="stopped")
			if not monitor.done():
				monitor.cancel()
				await join_cancelled((monitor,))
			else:
				await monitor
			if process_id in self._handles:
				await self._handles[process_id].terminate()
				self._handles.pop(process_id)
			self._monitors.pop(process_id)
		if record.status in {"starting", "running"}:
			return self._update(process_id, status="stopped")
		return self.read(process_id)

	async def restart(self, process_id):
		record = await self.stop(process_id)
		return await self.start(record.spec)

	def resolve_stopped(self, process_id, evidence):
		if self._closed:
			raise RuntimeError("Application runtime closed")
		if self.read(process_id).status != "unknown":
			raise StateConflictError("Only unowned unknown processes require host reconciliation")
		if not evidence.strip():
			raise ValueError("Host must supply evidence that the original process is no longer running")
		return self._update(process_id, status="stopped", detail=evidence)

	async def command(self, request: CommandRequest):
		request = CommandRequest.model_validate(request.model_dump())
		if self._closed:
			raise RuntimeError("Application runtime closed")
		if self._calls:
			raise StateConflictError("Another build or startup is active")
		current = asyncio.current_task()
		assert current is not None
		self._calls[current] = None
		try:
			result = await self._commands.run(
				CommandSpec(
					argv=list(request.argv),
					cwd=request.cwd,
					env={"OMP_NUM_THREADS": "1", **request.env},
					timeout=request.timeout,
				)
			)
			if result.timed_out or result.exit_code != 0:
				raise RuntimeError(f"Command failed: {result}")
			root = Path(request.cwd).resolve()
			for name in request.outputs:
				path = (root / name).resolve()
				if not path.is_relative_to(root) or not path.is_file():
					raise FileNotFoundError(f"Missing command output within project: {name}")
			return result
		finally:
			self._calls.pop(current, None)

	async def close(self):
		self._closed = True
		calls = tuple(self._calls)
		for call in calls:
			call.cancel()
		results = await asyncio.gather(*calls, return_exceptions=True)
		errors = [
			item for item in results if isinstance(item, BaseException) and not isinstance(item, asyncio.CancelledError)
		]
		results = await asyncio.gather(
			*(self.stop(identifier) for identifier in self._monitors.keys() | self._handles.keys()),
			return_exceptions=True,
		)
		errors.extend(item for item in results if isinstance(item, BaseException))
		if errors:
			raise BaseExceptionGroup("Application shutdown failed", errors)

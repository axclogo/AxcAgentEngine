"""Injected deterministic ports; no application process is created. 注入确定性端口，不创建应用进程。"""

import asyncio
import hashlib
import json
from pathlib import Path

from axc_agent_engine.extensions.commands import CommandResult
from axc_agent_engine.plugins.general.testing.interaction_test.host import Capture, Observation


class MemoryHandle:
	def __init__(self):
		self.identity = "fixture-handle"
		self.returncode = None
		self.event = asyncio.Event()
		self.terminations = 0

	async def wait(self):
		await self.event.wait()
		return self.returncode

	async def terminate(self):
		self.terminations += 1
		self.returncode = -15
		self.event.set()


class MemoryProcesses:
	def __init__(self):
		self.handles = []

	async def launch(self, spec, log):
		log.write_text("READY\n")
		handle = MemoryHandle()
		self.handles.append(handle)
		return handle


class FixtureCommands:
	def __init__(self):
		self.requests = []
		self.error = ""
		self.passed = True

	async def run(self, spec):
		self.requests.append(spec)
		if self.error:
			return CommandResult(0, stderr=self.error)
		if "--version" in spec.argv:
			return CommandResult(0, stdout="4.5.1.test-port")
		if any(value.endswith("inspect.gd") for value in spec.argv):
			Path(spec.argv[-1]).write_text(json.dumps({"name": "Fixture", "export_presets": ["Pack"]}))
		elif any(value.endswith("playtest.gd") for value in spec.argv):
			folder = Path(spec.argv[-1])
			(folder / "result.json").write_text(
				json.dumps({"checks": [{"step": 0, "passed": self.passed}], "snapshots": []})
			)
		elif any(value.startswith("--export-") for value in spec.argv):
			Path(spec.argv[-1]).write_bytes(b"fixture-export")
		return CommandResult(0)


class MemorySession:
	def __init__(self, spec, folder):
		self.spec, self.folder = spec, folder
		self.lock = asyncio.Lock()
		self.count = 0
		self.closed = False
		self.error = False

	async def inspect(self, state=False):
		return Observation(
			session_id=self.folder.name,
			url=self.spec.url,
			title="Fixture",
			text=f"Score {self.count}",
			state={"score": self.count} if state else None,
			errors=("error",) if self.error else (),
		)

	async def act(self, action):
		if action.kind == "wait":
			await asyncio.sleep(action.duration_ms / 1000)
		else:
			self.count += 1
		return await self.inspect()

	async def capture(self):
		path = self.folder / "fixture.png"
		path.write_bytes(b"fixture bytes, not real pixels")
		return Capture(
			path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest(), session_id=self.folder.name
		)

	async def close(self):
		self.closed = True
		return {"session_id": self.folder.name, "closed": True, "video": None}


class MemoryInteraction:
	def __init__(self):
		self.sessions = []

	async def open(self, spec, folder):
		session = MemorySession(spec, folder)
		self.sessions.append(session)
		return session
